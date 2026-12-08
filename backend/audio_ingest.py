"""Safe audio upload and ffprobe facts for Audio2Video."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any


SUPPORTED_AUDIO_EXTENSIONS = frozenset({".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm"})
UPLOAD_CHUNK_BYTES = 1024 * 1024


class AudioIngestError(RuntimeError):
    code = "audio_ingest_error"


class InvalidAudioFilename(AudioIngestError):
    code = "invalid_audio_filename"


class AudioTooLarge(AudioIngestError):
    code = "audio_too_large"


class AudioProbeError(AudioIngestError):
    code = "audio_probe_failed"


def safe_filename(filename: str | None) -> tuple[str, str]:
    value = str(filename or "").strip()
    if not value or "\x00" in value or "/" in value or "\\" in value:
        raise InvalidAudioFilename("Choose an audio file by its filename, not a path.")
    candidate = Path(value)
    suffix = candidate.suffix.casefold()
    if candidate.name != value or suffix not in SUPPORTED_AUDIO_EXTENSIONS:
        choices = ", ".join(sorted(SUPPORTED_AUDIO_EXTENSIONS))
        raise InvalidAudioFilename(f"Unsupported audio file. Use one of: {choices}.")
    stem = candidate.stem.strip(" .")
    if not stem:
        raise InvalidAudioFilename("The audio filename must have a readable name.")
    return value, suffix


async def save_upload(upload: Any, staging_dir: str | Path, *, max_bytes: int) -> dict[str, Any]:
    original_name, suffix = safe_filename(getattr(upload, "filename", None))
    target = Path(staging_dir).resolve() / f"input{suffix}.partial"
    digest = hashlib.sha256()
    size = 0
    try:
        with target.open("wb") as handle:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise AudioTooLarge(f"Audio exceeds the {max_bytes} byte upload limit.")
                handle.write(chunk)
                digest.update(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if size <= 0:
            raise AudioIngestError("The uploaded audio file is empty.")
        final = target.with_suffix("")
        os.replace(target, final)
    except AudioIngestError:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except (OSError, TypeError, ValueError) as exc:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise AudioIngestError("The uploaded audio could not be written safely.") from exc
    return {"filename": original_name, "suffix": suffix, "path": final, "bytes": size, "sha256": digest.hexdigest()}


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def probe_audio(path: str | Path, *, timeout_seconds: float = 60.0, max_duration_seconds: float = 6 * 60 * 60) -> dict[str, Any]:
    command = shutil.which("ffprobe")
    if not command:
        raise AudioProbeError("ffprobe is unavailable. Install FFmpeg or keep the bundled runtime discoverable.")
    source = Path(path).resolve()
    if not source.is_file():
        raise AudioProbeError("The uploaded audio disappeared before it could be probed.")
    argv = [
        command, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(source),
    ]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_seconds, check=False)
    except subprocess.TimeoutExpired as exc:
        raise AudioProbeError("ffprobe timed out while inspecting the audio.") from exc
    except (OSError, ValueError) as exc:
        raise AudioProbeError(f"ffprobe could not be started ({type(exc).__name__}).") from exc
    if result.returncode != 0:
        raise AudioProbeError("ffprobe rejected the uploaded audio; choose a readable audio file.")
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError, UnicodeError) as exc:
        raise AudioProbeError("ffprobe returned malformed inspection data.") from exc
    streams = payload.get("streams") if isinstance(payload, dict) else None
    audio_streams = [item for item in streams or [] if isinstance(item, dict) and item.get("codec_type") == "audio"]
    if not audio_streams:
        raise AudioProbeError("The selected file contains no audio stream.")
    fmt = payload.get("format") if isinstance(payload, dict) and isinstance(payload.get("format"), dict) else {}
    duration = _number(fmt.get("duration"))
    if duration is None:
        duration = max((_number(item.get("duration")) or 0.0 for item in audio_streams), default=0.0)
    if duration <= 0 or duration > max_duration_seconds:
        raise AudioProbeError(f"Audio duration must be between 0 and {max_duration_seconds / 3600:.1f} hours.")
    first = audio_streams[0]
    sample_rate = _number(first.get("sample_rate"))
    channels = first.get("channels")
    try:
        channels = int(channels) if channels is not None else None
    except (TypeError, ValueError, OverflowError):
        channels = None
    return {
        "duration_seconds": round(duration, 6),
        "format_name": str(fmt.get("format_name") or ""),
        "codec_name": str(first.get("codec_name") or ""),
        "sample_rate": int(sample_rate) if sample_rate is not None else None,
        "channels": channels,
        "audio_stream_count": len(audio_streams),
    }

