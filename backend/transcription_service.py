"""Durable, streaming transcription with ordered Groq fallbacks.

Groq returns timestamped JSON after each request rather than a token stream.
The service uses bounded, slightly overlapping audio chunks so every completed
chunk can be committed to ``transcript.live.json`` immediately.  A failed
credential or unavailable model is skipped for the rest of the run. A bad
chunk result does not disable that provider for later chunks.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import logging
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from typing import Any, Callable

from .artifact_store import ArtifactError, ArtifactStore
from .config import Settings
from .groq_transcription import (
    GroqProvider,
    GroqProviderError,
    configured_groq_providers,
    language_request,
    transcribe_file,
)
from .schemas import canonical_transcript, has_spoken_text


LOGGER = logging.getLogger(__name__)


def _disables_provider(code: str | None) -> bool:
    """Only provider-wide failures invalidate subsequent chunk requests."""
    return code in {
        "auth_error", "forbidden", "model_unavailable",
        "local_model_unavailable",
    }

CHUNK_SECONDS = 5.0
# Give the decoder a complete lead-in utterance instead of a clipped syllable.
# Only words inside the current committed window are retained below.
CHUNK_OVERLAP_SECONDS = 10.0


_PROVIDER_INSTRUCTION_ECHOES = frozenset({
    "do not translate",
    "transcribe hindi faithfully in devanagari preserve english names and technical terms do not translate",
    "transcribe english faithfully preserve names numbers and technical terms do not translate",
})


def _normalise_provider_echo_text(value: Any) -> str:
    """Canonicalise only enough to recognise an echoed ASR instruction."""

    text = str(value or "").casefold()
    text = re.sub(r"[^\w\u0900-\u097f]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def _is_provider_instruction_echo(value: Any) -> bool:
    """Identify the exact guidance text leaking into a transcript segment.

    Groq receives a short language-guidance prompt. That prompt is not source
    audio. If Whisper returns one of those exact strings as a segment, the
    chunk is not trustworthy and must be rejected at the provider boundary so
    the existing provider fallback can transcribe the same chunk again.
    Near matches and ordinary source sentences are deliberately not treated
    as echoes.
    """

    return _normalise_provider_echo_text(value) in _PROVIDER_INSTRUCTION_ECHOES


class TranscriptionError(RuntimeError):
    code = "transcription_failed"


class TranscriptionCancelled(TranscriptionError):
    code = "cancelled"


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: dict[str, Any]
    model: str
    device: str
    artifact_sha256: str
    segment_count: int
    provider: str = "groq-1"
    language: str = "hindi"


def _normalise_language(value: str | None) -> str:
    normalized = str(value or "hindi").strip().casefold()
    if normalized in {"hindi", "hi"}:
        return "hindi"
    if normalized in {"english", "en"}:
        return "english"
    raise TranscriptionError("Transcription language must be Hindi or English; Hinglish is not supported.")


def _normalise_live_segment(raw: Any, duration_seconds: float, segment_id: int,
                            *, offset_seconds: float = 0.0,
                            minimum_start_seconds: float = 0.0) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    try:
        start = float(raw.get("start", raw.get("start_seconds", 0.0))) + offset_seconds
        end = float(raw.get("end", raw.get("end_seconds", start - offset_seconds))) + offset_seconds
        start = max(minimum_start_seconds, min(duration_seconds, start))
        end = max(minimum_start_seconds, min(duration_seconds, end))
    except (TypeError, ValueError, OverflowError):
        return None
    text = str(raw.get("text") or "").strip()
    if end <= start or not has_spoken_text(text):
        return None
    words = []
    for word in raw.get("words") or []:
        if not isinstance(word, dict):
            continue
        word_text = str(word.get("word") or "").strip()
        try:
            word_start = float(word.get("start")) + offset_seconds
            word_end = float(word.get("end")) + offset_seconds
        except (TypeError, ValueError, OverflowError):
            continue
        if not word_text or word_end <= word_start:
            continue
        words.append({
            "word": word_text,
            "start": max(start, word_start),
            "end": min(end, word_end),
        })
    result = {
        "id": segment_id,
        "start_seconds": round(start, 6),
        "end_seconds": round(end, 6),
        "text": text,
        "words": words,
    }
    if raw.get("timing_granularity") == "segment":
        result["timing_granularity"] = "segment"
        if isinstance(raw.get("timing_provenance"), dict):
            result["timing_provenance"] = dict(raw["timing_provenance"])
    return result


def _excessive_provider_word_spans(
    raw_segments: Any, *, duration_seconds: float, maximum_seconds: float | None,
    offset_seconds: float = 0.0, minimum_start_seconds: float = 0.0,
    first_segment_id: int = 0,
) -> list[dict[str, Any]]:
    """Reject a provider chunk before committing impossible word timing."""
    if maximum_seconds is None or maximum_seconds <= 0 or not isinstance(raw_segments, list):
        return []
    issues: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_segments):
        segment = _normalise_live_segment(
            raw, duration_seconds, first_segment_id + index,
            offset_seconds=offset_seconds,
            minimum_start_seconds=minimum_start_seconds,
        )
        if segment is None:
            continue
        for word in segment["words"]:
            word_start = float(word["start"])
            word_end = float(word["end"])
            span = word_end - word_start
            if span > maximum_seconds:
                issues.append({
                    "segment_id": segment["id"],
                    "word": word["word"],
                    "start_seconds": round(word_start, 6),
                    "end_seconds": round(word_end, 6),
                    "duration_seconds": round(span, 3),
                    "maximum_frame_seconds": maximum_seconds,
                })
    return issues


def _transcript_text(transcript: dict[str, Any]) -> str:
    return "\n".join(
        f"[{segment['start_seconds']:.3f} - {segment['end_seconds']:.3f}] {segment['text']}"
        for segment in transcript.get("segments", [])
    ) + ("\n" if transcript.get("segments") else "")


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _read_live_state(artifacts: ArtifactStore, session_id: str,
                     duration_seconds: float, *, expected_attempt: int | None = None,
                     expected_source_sha256: str | None = None,
                     expected_timing_granularity: str | None = None) -> tuple[list[dict[str, Any]], float, int, list[dict[str, Any]]]:
    value: dict[str, Any] | None = None
    for name in ("transcript.live.json", "transcript.json"):
        try:
            candidate = artifacts.read_json(session_id, name)
        except (ArtifactError, OSError, TypeError, ValueError):
            continue
        if not isinstance(candidate, dict):
            continue
        if expected_timing_granularity and candidate.get("timing_granularity") != expected_timing_granularity:
            continue
        if expected_attempt is not None:
            try:
                saved_attempt = int(candidate.get("attempt") or 0)
                resuming_committed_segments = (
                    0 < saved_attempt < int(expected_attempt)
                    and bool(expected_source_sha256)
                    and candidate.get("timing_granularity") == "segment"
                    and candidate.get("completed_chunks") is not None
                )
                if saved_attempt != int(expected_attempt) and not resuming_committed_segments:
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
        if expected_source_sha256 and str(candidate.get("source_sha256") or "").strip().lower() != str(expected_source_sha256).strip().lower():
            continue
        value = candidate
        break
    if value is None:
        return [], 0.0, 0, []
    segments: list[dict[str, Any]] = []
    for raw in value.get("segments") or []:
        segment = _normalise_live_segment(raw, duration_seconds, len(segments))
        if segment is not None:
            segments.append(segment)
    completed_until = max(0.0, min(duration_seconds, _safe_float(value.get("completed_until_seconds"))))
    raw_completed_chunks = value.get("completed_chunks")
    completed_chunks = max(0, int(_safe_float(raw_completed_chunks)))
    if raw_completed_chunks is None and completed_until > 0:
        completed_chunks = int(math.floor((completed_until + 0.001) / CHUNK_SECONDS))
    # New live artifacts carry an explicit commit count. A segment emitted by
    # Whisper before its chunk finishes is useful to the live UI, but it is
    # not durable pipeline progress. Remove only that uncommitted tail when a
    # worker resumes so a provider switch cannot duplicate or preserve stale
    # text from a failed chunk.
    if raw_completed_chunks is not None:
        committed_boundary = min(duration_seconds, _safe_float(
            value.get("committed_until_seconds"), completed_chunks * CHUNK_SECONDS,
        ))
        completed_chunks = int(math.floor((committed_boundary + 0.001) / CHUNK_SECONDS))
        if value.get("timing_granularity") == "segment" and committed_boundary == duration_seconds:
            # The last submitted clip may be shorter than five seconds. Its
            # provider response is nevertheless committed, not a partial tail
            # to throw away after an interruption before final JSON persistence.
            completed_chunks = int(math.ceil(duration_seconds / CHUNK_SECONDS))
        committed_boundary = min(duration_seconds, completed_chunks * CHUNK_SECONDS)
        if committed_boundary <= 0:
            segments = []
        else:
            segments = [
                segment for segment in segments
                if float(segment.get("end_seconds") or 0.0) <= committed_boundary + 0.01
            ]
        for index, segment in enumerate(segments):
            segment["id"] = index
    attempts = [item for item in (value.get("provider_attempts") or []) if isinstance(item, dict)]
    return segments, completed_until, completed_chunks, attempts


def _write_chunk(source: Path, output: Path, *, start_seconds: float,
                 end_seconds: float, cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise TranscriptionCancelled("Transcription was cancelled while preparing an audio chunk.")
    duration = max(0.05, end_seconds - start_seconds)
    command = [
        "ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, start_seconds):.3f}",
        "-i", str(source), "-t", f"{duration:.3f}", "-vn", "-ac", "1",
        "-ar", "16000", "-c:a", "flac", "-frame_size", "1024", str(output),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise TranscriptionError(f"Could not prepare the audio chunk ({type(exc).__name__}).") from exc
    if result.returncode != 0 or not output.is_file() or output.stat().st_size <= 0:
        raise TranscriptionError(f"Could not prepare a readable audio chunk with FFmpeg: {result.stderr.strip()[-1500:]}")


def _speech_context_starts(source: Path, duration_seconds: float) -> list[float]:
    """Start decoder context in a measured pause, never at arbitrary pre-roll."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(source), "-vn", "-af",
         "silencedetect=noise=-30dB:d=0.15", "-f", "null", "-"],
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode:
        raise TranscriptionError("Could not measure speech boundaries with FFmpeg.")
    pauses = [0.0]
    beginning = None
    for line in result.stderr.splitlines():
        start = re.search(r"silence_start: ([0-9.]+)", line)
        end = re.search(r"silence_end: ([0-9.]+)", line)
        if start:
            beginning = float(start.group(1))
        if end and beginning is not None:
            pauses.append((beginning + float(end.group(1))) / 2)
            beginning = None
    starts = []
    cursor = 0
    for index in range(max(1, int(math.ceil(duration_seconds / CHUNK_SECONDS)))):
        boundary = index * CHUNK_SECONDS
        while cursor + 1 < len(pauses) and pauses[cursor + 1] <= boundary:
            cursor += 1
        starts.append(pauses[cursor])
    return starts


def _same_path(left: str | os.PathLike[str] | None, right: Path) -> bool:
    if not left:
        return False
    try:
        return Path(left).resolve(strict=False) == right.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False


def _directory_is_empty(path: Path) -> bool:
    try:
        if not path.exists():
            return True
        if not path.is_dir():
            return False
        with os.scandir(path) as entries:
            return next(entries, None) is None
    except OSError:
        return False


@contextmanager
def _asr_temp_directory(session_id: str):
    """Keep Windows scratch cleanup from replacing the transcription result.

    TemporaryDirectory cleanup is housekeeping, not the ASR result. On Windows,
    a failed final RemoveDirectory can raise WinError 1450 after all chunk files
    were already removed. Preserve any active transcription exception; if
    transcription succeeded, accept only that exact empty-root condition and
    report it. Never treat a directory that may still contain audio as clean.
    """

    temporary = tempfile.TemporaryDirectory(prefix="audio2video-asr-")
    temp_root = Path(temporary.name)
    primary_error: BaseException | None = None
    try:
        yield temp_root
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            temporary.cleanup()
        except OSError as cleanup_error:
            empty_root = _directory_is_empty(temp_root)
            winerror = getattr(cleanup_error, "winerror", None)
            LOGGER.warning(
                "transcription_scratch_cleanup_failed session=%s winerror=%s empty_root=%s error_type=%s",
                session_id, winerror, empty_root, type(cleanup_error).__name__,
                exc_info=(type(cleanup_error), cleanup_error, cleanup_error.__traceback__),
            )
            note = (
                "Temporary ASR scratch cleanup also failed "
                f"(winerror={winerror}, empty_root={empty_root})."
            )
            if primary_error is not None:
                add_note = getattr(primary_error, "add_note", None)
                if add_note is not None:
                    add_note(note)
            elif not (
                winerror == 1450
                and _same_path(getattr(cleanup_error, "filename", None), temp_root)
                and empty_root
            ):
                raise


def _provider_sequence(settings: Settings, selected: list[str] | None) -> list[GroqProvider | None]:
    providers = configured_groq_providers(
        model=getattr(settings, "groq_transcription_model", None),
        base_url=getattr(settings, "groq_api_base_url", None),
    )
    by_id = {provider.id: provider for provider in providers}
    ordered: list[GroqProvider | None] = []
    requested = [str(item).strip() for item in (selected or []) if str(item).strip()]
    if not requested:
        requested = [provider.id for provider in providers]
    for provider_id in requested:
        if provider_id == "local" or provider_id == "whisper-local":
            continue
        provider = by_id.get(provider_id)
        if provider is not None and provider not in ordered:
            ordered.append(provider)
    # If a browser selection is stale after .env changes, do not silently lose
    # a configured key. Append the current keys; never select local Whisper.
    for provider in providers:
        if provider not in ordered:
            ordered.append(provider)
    return ordered


def transcribe_session(*, session_id: str, audio_path: str | Path, duration_seconds: float,
                       attempt: int, settings: Settings, store: Any,
                       artifacts: ArtifactStore, emit: Callable[..., Any],
                       cancel_event: threading.Event | None = None,
                       language: str = "hindi",
                       provider_order: list[str] | None = None,
                       maximum_word_seconds: float | None = None) -> TranscriptionResult:
    """Transcribe in bounded chunks and commit live progress after each result."""
    if cancel_event is not None and cancel_event.is_set():
        raise TranscriptionCancelled("Transcription was cancelled before provider startup.")
    duration = max(0.01, float(duration_seconds))
    language_name = _normalise_language(language)
    language_code, _ = language_request(language_name)
    sequence = _provider_sequence(settings, provider_order)
    if not sequence:
        raise TranscriptionError("No Groq API credential is configured. Local Whisper is disabled.")
    source = Path(audio_path).resolve()
    source_sha256 = ""
    try:
        current_session = store.get_session(session_id)
    except (AttributeError, OSError, RuntimeError):
        current_session = None
    if isinstance(current_session, dict):
        try:
            current_attempt = int(current_session.get("attempt") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise TranscriptionError("The transcription session has invalid attempt provenance.") from exc
        if current_attempt > 0 and current_attempt != int(attempt):
            raise TranscriptionError("The transcription worker has stale session-attempt provenance.")
        source_sha256 = str(current_session.get("source_sha256") or "").strip().lower()
    segments, completed_until, completed_chunks, attempts = _read_live_state(
        artifacts, session_id, duration,
        expected_attempt=int(attempt),
        expected_source_sha256=source_sha256 or None,
        expected_timing_granularity="segment",
    )
    total_chunks = max(1, int(math.ceil(duration / CHUNK_SECONDS)))
    failed_provider_ids: set[str] = {
        str(item.get("provider") or "")
        for item in attempts
        if str(item.get("status") or "") in {"failed", "unavailable"}
        and _disables_provider(item.get("code"))
    }
    active_index = 0
    active_provider_label = ""
    active_provider_id = ""
    active_model = ""
    active_device = "groq"
    if segments:
        # A complete checkpoint may require zero new requests. Restore the
        # actual producer, not today's selected key/model or a local default.
        provenance = segments[-1].get("timing_provenance") or {}
        active_provider_id = str(provenance.get("provider") or "").strip()
        active_model = str(provenance.get("model") or "").strip()
        if not active_provider_id.startswith("groq-") or not active_model:
            raise TranscriptionError("The committed segment checkpoint is missing Groq provider/model provenance.")
        active_provider_label = next(
            (provider.label for provider in sequence if provider is not None and provider.id == active_provider_id),
            active_provider_id,
        )

    def record_attempt(provider_id: str, label: str, status: str, code: str | None = None,
                       chunk_index: int | None = None,
                       limits: dict[str, Any] | None = None,
                       request_id: str | None = None) -> None:
        item: dict[str, Any] = {"provider": provider_id, "label": label, "status": status}
        if code:
            item["code"] = code
        if chunk_index is not None:
            item["chunk_index"] = int(chunk_index)
        if limits:
            item["limits"] = dict(limits)
        if request_id:
            item["request_id"] = str(request_id)
        attempts.append(item)
        try:
            store.update_transcription_selection(
                session_id, provider_used=active_provider_id,
                provider_attempts=attempts[-100:],
            )
        except (AttributeError, OSError, RuntimeError):
            pass

    def persist_live(*, chunk_index: int, completed: float,
                     committed_chunk_count: int, provider_id: str,
                     provider_model: str, provider_device: str,
                     emit_segment: dict[str, Any] | None = None) -> None:
        nonlocal active_provider_id, active_provider_label, active_model, active_device
        active_provider_id = provider_id
        active_model = provider_model
        active_device = provider_device
        live = {
            "version": 1,
            "timing_granularity": "segment",
            "session_id": session_id,
            "attempt": int(attempt),
            "source_sha256": source_sha256 or None,
            "language": language_code,
            "duration_seconds": duration,
            "segments": segments,
            "completed_until_seconds": round(min(duration, completed), 6),
            "committed_until_seconds": round(min(duration, committed_chunk_count * CHUNK_SECONDS), 6),
            "completed_chunks": int(committed_chunk_count),
            "chunk_seconds": CHUNK_SECONDS,
            "provider": provider_id,
            "provider_attempts": attempts[-100:],
        }
        artifact = artifacts.write_json(session_id, "transcript.live.json", live)
        store.upsert_transcription(
            session_id, model=provider_model, provider=provider_id, language=language_name,
            device=provider_device, duration_seconds=duration, segment_count=len(segments),
            completed_seconds=min(duration, completed), chunk_index=committed_chunk_count,
            artifact_path="transcript.live.json", artifact_sha256=str(artifact["sha256"]),
            status="running", attempt=attempt,
        )
        store.update_transcription_selection(
            session_id, provider_used=provider_id, provider_attempts=attempts[-100:],
        )
        if emit_segment is not None:
            emit(
                "transcribing", "segment_ready", segment_count=len(segments),
                start_seconds=emit_segment["start_seconds"],
                end_seconds=emit_segment["end_seconds"],
                completed_seconds=min(duration, completed),
                live_artifact_sha256=str(artifact["sha256"]),
                provider=provider_id,
            )

    def append_segment(raw: Any, *, offset: float, minimum_start: float,
                       chunk_index: int, completed: float, provider_id: str,
                       provider_model: str, provider_device: str,
                       streaming: bool = False,
                       seen_chunk_keys: set[tuple[float, float, str]]) -> None:
        if isinstance(raw, dict) and _is_provider_instruction_echo(raw.get("text")):
            # Local Whisper is the terminal fallback, so it cannot switch to
            # another provider here. Still keep the known instruction out of
            # the durable transcript if it appears on that path.
            return
        segment = _normalise_live_segment(
            raw, duration, len(segments), offset_seconds=offset,
            minimum_start_seconds=minimum_start,
        )
        if segment is None:
            return
        key = (
            round(segment["start_seconds"], 3),
            round(segment["end_seconds"], 3),
            " ".join(segment["text"].split()).casefold(),
        )
        # A local Whisper chunk emits segments as they are decoded, then also
        # returns its authoritative segment list. Keep an unbounded per-chunk
        # identity set so that callback/result duplicates remain detectable
        # even when the chunk contains more than the recent-history window.
        if key in seen_chunk_keys:
            return
        for existing in segments[-12:]:
            existing_key = (
                round(existing["start_seconds"], 3),
                round(existing["end_seconds"], 3),
                " ".join(existing["text"].split()).casefold(),
            )
            if key == existing_key:
                return
        seen_chunk_keys.add(key)
        segment["id"] = len(segments)
        segments.append(segment)
        persist_live(
            chunk_index=chunk_index,
            completed=(min(completed, segment["end_seconds"]) if streaming else completed),
            committed_chunk_count=completed_chunks, provider_id=provider_id,
            provider_model=provider_model, provider_device=provider_device,
            emit_segment=segment,
        )

    with _asr_temp_directory(session_id) as temp_root:
        for chunk_index in range(completed_chunks, total_chunks):
            if cancel_event is not None and cancel_event.is_set():
                raise TranscriptionCancelled("Transcription was cancelled before the next audio chunk.")
            chunk_start = min(duration, chunk_index * CHUNK_SECONDS)
            chunk_end = min(duration, (chunk_index + 1) * CHUNK_SECONDS)
            if chunk_end <= chunk_start:
                continue
            # Disjoint bounded requests retain every audio sample exactly once.
            # A long decoder-context segment cannot safely be clipped to a
            # shorter commit window: its text may describe either side of it.
            source_start = chunk_start
            chunk_path = temp_root / f"chunk-{chunk_index:05d}.flac"
            _write_chunk(source, chunk_path, start_seconds=source_start, end_seconds=chunk_end, cancel_event=cancel_event)
            completed = chunk_end
            successful = False
            last_error: str = ""

            for provider_index in range(len(sequence)):
                provider = sequence[provider_index]
                if provider is None:
                    continue
                provider_id = provider.id
                provider_label = provider.label
                if provider_id in failed_provider_ids:
                    continue
                attempt_segments = list(segments)
                attempt_committed_chunks = completed_chunks
                seen_chunk_keys: set[tuple[float, float, str]] = set()

                def rollback_uncommitted_segments() -> None:
                    """Remove provisional output before fallback or final replacement."""

                    segments[:] = attempt_segments
                    for index, segment in enumerate(segments):
                        segment["id"] = index
                    seen_chunk_keys.clear()
                    persist_live(
                        chunk_index=chunk_index,
                        completed=min(duration, attempt_committed_chunks * CHUNK_SECONDS),
                        committed_chunk_count=attempt_committed_chunks,
                        provider_id=active_provider_id,
                        provider_model=active_model,
                        provider_device=active_device,
                    )

                try:
                    record_attempt(provider_id, provider_label, "running", chunk_index=chunk_index)
                    emit("transcribing", "provider_started", provider=provider_id, provider_label=provider_label, model=provider.model, chunk_index=chunk_index, chunk_count=total_chunks, start_seconds=chunk_start, end_seconds=chunk_end)
                    result = transcribe_file(
                        provider, chunk_path, language=language_name, prompt="",
                        timeout_seconds=min(900.0, settings.job_timeout_seconds),
                        cancel_event=cancel_event,
                    )
                    if any(
                        isinstance(raw, dict) and _is_provider_instruction_echo(raw.get("text"))
                        for raw in (result.get("segments") or [])
                    ):
                        raise GroqProviderError(
                            "The transcription provider echoed its guidance prompt into the audio transcript.",
                            code="invalid_transcript",
                            provider_id=provider.id,
                        )
                    raw_segments = result.get("segments") or []
                    if result.get("timing_granularity") == "segment":
                        artifacts.write_json(
                            session_id, f"transcription-responses/attempt-{attempt}-chunk-{chunk_index}-{provider_id}.json",
                            {"source_start_seconds": source_start, "source_end_seconds": chunk_end,
                             "provider_id": provider_id, "provider_model": provider.model,
                             "request_id": result.get("request_id"),
                             "timing_granularity": "segment", "response": result.get("provider_response")},
                        )
                        for raw in raw_segments:
                            try:
                                start = float(raw["start"])
                                end = float(raw["end"])
                            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                                raise GroqProviderError("Groq returned a segment without finite timing.", code="invalid_timestamps", provider_id=provider.id) from exc
                            # FFmpeg's requested duration is serialized in
                            # milliseconds. Keep that exact clock precision,
                            # not a wider validation window or an invented cut.
                            if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= round(chunk_end - source_start, 3)):
                                raise GroqProviderError(
                                    f"Groq segment timing is outside its submitted audio: start={start}, end={end}, clip_seconds={round(chunk_end - source_start, 3)}.",
                                    code="invalid_timestamps", provider_id=provider.id,
                                )
                            raw["timing_provenance"] = {
                                "provider": provider_id, "model": provider.model,
                                "request_id": result.get("request_id"),
                                "source_start_seconds": source_start, "source_end_seconds": chunk_end,
                                "provider_start_seconds": raw.get("start"), "provider_end_seconds": raw.get("end"),
                            }
                    timing_issues = _excessive_provider_word_spans(
                        raw_segments, duration_seconds=duration,
                        maximum_seconds=maximum_word_seconds,
                        offset_seconds=source_start,
                        minimum_start_seconds=chunk_start,
                        first_segment_id=len(attempt_segments),
                    )
                    if timing_issues:
                        raise GroqProviderError(
                            "The transcription provider returned an invalid word timestamp. "
                            f"First issue: {timing_issues[0]}",
                            code="invalid_timestamps",
                            provider_id=provider.id,
                        )
                    for raw in raw_segments:
                        append_segment(
                            raw, offset=source_start, minimum_start=chunk_start,
                            chunk_index=chunk_index, completed=completed,
                            provider_id=provider_id, provider_model=provider.model,
                            provider_device="groq",
                            seen_chunk_keys=seen_chunk_keys,
                        )
                    active_index = provider_index
                    active_provider_id = provider_id
                    active_provider_label = provider_label
                    active_model = provider.model
                    active_device = "groq"
                    record_attempt(
                        provider_id, provider_label, "ready", chunk_index=chunk_index,
                        limits=result.get("limits") or {}, request_id=result.get("request_id"),
                    )
                    emit(
                        "transcribing", "provider_limits", provider=provider_id,
                        limits=result.get("limits") or {}, chunk_index=chunk_index,
                        request_id=result.get("request_id"),
                        streaming_mode=result.get("streaming_mode") or "chunked_events",
                    )
                    successful = True
                    break
                except GroqProviderError as exc:
                    if exc.code == "cancelled":
                        raise TranscriptionCancelled("Transcription was cancelled during a Groq request.") from exc
                    LOGGER.warning(
                        "groq_transcription_failed session=%s chunk=%s provider=%s code=%s detail=%s",
                        session_id, chunk_index, provider_id, exc.code, str(exc),
                    )
                    last_error = str(exc)[:300]
                    if _disables_provider(exc.code):
                        failed_provider_ids.add(provider_id)
                    record_attempt(
                        provider_id, provider_label, "failed", exc.code, chunk_index,
                        limits=exc.limits,
                    )
                    try:
                        rollback_uncommitted_segments()
                    except (ArtifactError, OSError, RuntimeError) as rollback_error:
                        LOGGER.warning(
                            "transcription_attempt_rollback_persist_failed session=%s chunk=%s provider=%s error_type=%s",
                            session_id, chunk_index, provider_id, type(rollback_error).__name__,
                        )
                    emit("transcribing", "provider_failed", provider=provider_id, provider_label=provider_label, error_code=exc.code, chunk_index=chunk_index, message="This provider failed; continuing with the next provider from this chunk.", limits=exc.limits)
                    continue

            if not successful:
                raise TranscriptionError(last_error or "Every configured transcription provider failed.")
            # Persist empty chunks too, so a restart resumes after silence.
            completed_chunks = chunk_index + 1
            persist_live(
                chunk_index=chunk_index, completed=completed,
                committed_chunk_count=completed_chunks,
                provider_id=active_provider_id, provider_model=active_model,
                provider_device=active_device,
            )
            emit("transcribing", "chunk_committed", chunk_index=chunk_index, chunk_count=total_chunks, completed_seconds=completed, provider=active_provider_id, segment_count=len(segments))

    canonical_input = {
        "version": 1,
        "language": language_code,
        "duration_seconds": duration,
        "segments": segments,
    }
    # Older adapters may still produce the version-1 word-timed schema. Never
    # relabel those rows as provider segment timing. The Groq adapter explicitly
    # labels every row, and reuse rejects artifacts without that provenance.
    if segments and all(row.get("timing_granularity") == "segment" for row in segments):
        canonical_input["timing_granularity"] = "segment"
    canonical = canonical_transcript(canonical_input, duration_seconds=duration)
    if not canonical["segments"]:
        # A silent or unusable source cannot produce a truthful educational
        # plan. Stop before Luna receives an empty transcript, so the engine
        # never fills the gap with invented slide content.
        raise TranscriptionError("No speech was detected in the audio; planning cannot start without transcript segments.")
    canonical["session_id"] = session_id
    canonical["attempt"] = int(attempt)
    canonical["source_sha256"] = source_sha256 or None
    transcript_artifact = artifacts.write_json(session_id, "transcript.json", canonical)
    artifacts.write_text(session_id, "transcript.txt", _transcript_text(canonical))
    store.upsert_transcription(
        session_id, model=active_model, provider=active_provider_id, language=language_name,
        device=active_device, duration_seconds=duration, segment_count=len(canonical["segments"]),
        completed_seconds=duration, chunk_index=total_chunks,
        artifact_path="transcript.json", artifact_sha256=str(transcript_artifact["sha256"]),
        status="complete", attempt=attempt,
    )
    store.update_transcription_selection(
        session_id, provider_used=active_provider_id, provider_attempts=attempts[-100:],
    )
    return TranscriptionResult(
        transcript=canonical, model=active_model, device=active_device,
        artifact_sha256=str(transcript_artifact["sha256"]),
        segment_count=len(canonical["segments"]), provider=active_provider_id,
        language=language_name,
    )
