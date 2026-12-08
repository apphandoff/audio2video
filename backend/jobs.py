"""Durable, restartable Audio2Video pipeline supervision."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
import base64
import binascii
import hashlib
import logging
import math
import os
import re
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable

from .artifact_store import ArtifactError, ArtifactStore, ArtifactValidationError
from .audio_ingest import AudioProbeError, probe_audio
from .audio_store import AudioStore, STAGE_NAMES, StoreConflictError, StoreError, TERMINAL_STATES, VISUAL_REVIEW_CHECK_KEYS
from .cinematic_storyboard import (
    CINEMATIC_LOCK_MANIFEST_PATH, cinematic_manifest_reference_matches,
    validate_cinematic_annotation_revision, validate_cinematic_slide_projection,
)
from .compiler import CompilerCancelled, CompilerError, compile_session, probe_compiled_video
from .config import Settings
from .events import EventRecorder
from .genre_modules import pacing_policy_for
from .image_generation_service import (
    ImageAspectRatioError,
    ImageGenerationError,
    ImageGenerationCancelled,
    ImageGenerationService,
    ImageGenerationUnavailable,
    ImageQuotaExceeded,
    ImageRateLimited,
)
from .openai_integration import (
    GPT_IMAGE_MODEL,
    IMAGE_GENERATION_SIZE,
    RESPONSES_IMAGE_GENERATION_ROUTE,
)
from .planning_service import PLAN_ARTIFACT_FORMAT, PLANNER_CONTRACT_VERSION, PlanningService, _transcript_language, update_analysis_context
from .render_contract import CANVAS, TEMPLATE_QUALITY, quality_for_template, template_for_slide
from .schemas import (
    ImageMapValidationError,
    TranscriptValidationError,
    canonical_transcript,
    validate_claim_extraction,
    validate_image_map,
    validate_outline,
    validate_plan,
)
from .slide_transitions import resolve_transition
from .session_contract import image_set_sha256, inspect_session_contract
from .source_identity import get_source_identity
from .transcription_service import (
    TranscriptionCancelled,
    TranscriptionError,
    transcribe_session,
)
from .visual_review_contract import (
    VisualReviewValidationError,
    validate_frame_evidence,
    validate_review_attestation,
)


LOGGER = logging.getLogger(__name__)


def _word_timing_exceeds_frame_cadence(
    transcript: dict[str, Any], maximum_seconds: float | None,
) -> list[dict[str, Any]]:
    """Return ASR word spans that make a valid frame cadence impossible."""
    if maximum_seconds is None or maximum_seconds <= 0:
        return []
    issues: list[dict[str, Any]] = []
    for segment in transcript.get("segments", []):
        if not isinstance(segment, dict):
            continue
        for word in segment.get("words", []):
            if not isinstance(word, dict):
                continue
            try:
                start = float(word.get("start"))
                end = float(word.get("end"))
            except (TypeError, ValueError, OverflowError):
                continue
            if end - start > maximum_seconds:
                issues.append({
                    "segment_id": segment.get("id"),
                    "word": str(word.get("word") or ""),
                    "start_seconds": start,
                    "end_seconds": end,
                    "duration_seconds": round(end - start, 3),
                    "maximum_frame_seconds": maximum_seconds,
                })
    return issues


class PipelineCancelled(RuntimeError):
    """A user cancelled a session before its next durable commit."""

    code = "cancelled"


class SupervisorStopping(RuntimeError):
    """The process is shutting down; leave the session resumable."""


class PipelineError(RuntimeError):
    code = "pipeline_failed"


def _safe_error_message(error: BaseException) -> str:
    """Keep provider/internal details out of durable user-visible events."""
    message = str(error).strip() or type(error).__name__
    message = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{16,}", "bearer [redacted]", message)
    message = re.sub(r"(?i)(?:access|refresh|id)[_-]?token\s*[:=]\s*[^\s,;]+", "token=[redacted]", message)
    message = re.sub(r"(?i)sk-[A-Za-z0-9_-]{12,}", "[redacted]", message)
    return message[:1000]


class PipelineSupervisor:
    """Own the worker queue and make every stage restart from committed facts."""

    def __init__(self, *, settings: Settings, store: AudioStore,
                 artifacts: ArtifactStore, events: EventRecorder,
                 image_service: ImageGenerationService | None = None,
                 planning_service: PlanningService | None = None):
        self.settings = settings
        self.store = store
        self.artifacts = artifacts
        self.events = events
        self.image_service = image_service or ImageGenerationService(settings=settings, artifacts=artifacts)
        self.planning_service = planning_service or PlanningService(
            settings=settings, store=store, artifacts=artifacts, image_service=self.image_service,
        )
        if planning_service is not None:
            self.planning_service.attach_image_service(self.image_service)
        # Serialize session pipeline execution while bounding image requests inside a stage.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audio2video-pipeline")
        self._lock = threading.RLock()
        self._futures: dict[str, Future[Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._stopping = threading.Event()
        self._started = False

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        excluded = tuple(dict.fromkeys(
            value.strip()
            for value in os.environ.get("AUDIO2VIDEO_RECOVERY_EXCLUDE_SESSION_IDS", "").split(",")
            if value.strip()
        ))
        recovered = self.store.recover_leases(exclude_session_ids=excluded)
        if recovered:
            LOGGER.info("recovered_audio2video_sessions count=%s", recovered)
        if excluded:
            LOGGER.info("audio2video_startup_recovery_exclusions count=%s", len(excluded))
        for session in self.store.active_sessions(exclude_session_ids=excluded):
            self.events.repair_projection(str(session["id"]))
            self.enqueue(str(session["id"]))

    def stop(self) -> None:
        self._stopping.set()
        with self._lock:
            events = list(self._cancel_events.values())
        for cancel_event in events:
            cancel_event.set()
        # Do not mark running sessions cancelled during process shutdown: the
        # lease recovery pass will put them back in the queue on next startup.
        self._executor.shutdown(wait=False, cancel_futures=True)

    def enqueue(self, session_id: str) -> bool:
        session_id = str(session_id or "").strip()
        if self._stopping.is_set() or not session_id:
            return False
        with self._lock:
            current = self._futures.get(session_id)
            if current is not None and not current.done():
                return False
            cancel_event = self._cancel_events.setdefault(session_id, threading.Event())
            cancel_event.clear()
            future = self._executor.submit(self._run_session, session_id, cancel_event)
            self._futures[session_id] = future
            future.add_done_callback(lambda completed, sid=session_id: self._finished(sid, completed))
        return True

    def cancel(self, session_id: str) -> dict[str, Any]:
        session = self.store.request_cancel(session_id)
        self.events.emit(session_id, stage="pipeline", kind="cancellation_requested")
        with self._lock:
            cancel_event = self._cancel_events.setdefault(session_id, threading.Event())
            cancel_event.set()
        return session

    def retry(self, session_id: str) -> dict[str, Any]:
        current = self.store.get_session(session_id)
        image_resume_codes = {
            "image_generation_failed", "image_generation_partial",
            "image_generation_unavailable", "image_quota_exhausted",
            "image_rate_limited", "pipeline_failed", "compiler_failed", "compiler_timeout",
        }
        if current and str(current.get("error_code") or "") in image_resume_codes:
            try:
                session = self.store.reset_for_image_retry(session_id)
                resume_stage = "generating_images"
            except StoreConflictError:
                session = self.store.reset_for_retry(session_id, preserve_transcript=True)
                resume_stage = "source"
        elif current and (
            (transcription := self.store.get_transcription(session_id))
            and transcription.get("status") == "complete"
            and transcription.get("artifact_sha256")
        ):
            session = self.store.reset_for_retry(session_id, preserve_transcript=True)
            resume_stage = "planning"
        else:
            session = self.store.reset_for_retry(session_id)
            resume_stage = "source"
        self.events.emit(
            session_id, stage="pipeline", kind="retry_requested",
            attempt=session["attempt"], resume_stage=resume_stage,
        )
        self.enqueue(session_id)
        return session

    def refresh_manifest(self, session_id: str) -> None:
        """Refresh the public projection after an API-owned review decision."""

        self._write_manifest(session_id)

    def _finished(self, session_id: str, future: Future[Any]) -> None:
        with self._lock:
            current = self._futures.get(session_id)
            if current is future:
                self._futures.pop(session_id, None)
                self._cancel_events.pop(session_id, None)
        try:
            future.result()
        except (SupervisorStopping, PipelineCancelled):
            return
        except Exception as exc:  # worker containment: _run_session also persists the failure
            LOGGER.error("audio2video_worker_exit session=%s error_type=%s", session_id, type(exc).__name__)

    def _check_cancel(self, session_id: str, cancel_event: threading.Event) -> None:
        if self._stopping.is_set():
            raise SupervisorStopping()
        if cancel_event.is_set() or self.store.is_cancel_requested(session_id):
            raise PipelineCancelled()

    def _emit(self, session_id: str, stage: str, kind: str, **payload: Any) -> dict[str, Any]:
        """Adapt stage callbacks to the recorder's session-scoped contract."""
        return self.events.emit(session_id, stage=stage, kind=kind, **payload)

    def _write_manifest(self, session_id: str) -> None:
        """Project current durable facts without copying private prompt text."""
        session = self.store.get_session(session_id)
        if session is None:
            return
        transcription = self.store.get_transcription(session_id)
        plan = self.store.get_plan(session_id)
        images = self.store.list_images(session_id)
        compilation = self.store.get_compilation(session_id)
        visual_review = self.store.get_visual_review(session_id)
        complete_images = [item for item in images if item.get("status") == "complete"]
        provider_provenance_complete = bool(complete_images) and all(
            str(item.get("provider_model") or "").strip()
            and str(item.get("provider_route") or "").strip()
            for item in complete_images
        )
        image_provider_models = {
            str(item.get("provider_model") or "") for item in images
            if str(item.get("provider_model") or "")
        }
        image_provider_routes = {
            str(item.get("provider_route") or "") for item in images
            if str(item.get("provider_route") or "")
        }
        image_set_digest: str | None = None
        if images and all(item.get("status") == "complete" for item in images):
            try:
                image_set_digest = image_set_sha256(images)
            except (TypeError, ValueError, OverflowError):
                image_set_digest = None
        # Never manufacture provider provenance for an empty or partial image
        # set.  A manifest is a projection of durable evidence, not a place to
        # repeat the configured default as if a provider response existed.
        actual_provider_model = next(iter(image_provider_models)) if provider_provenance_complete and len(image_provider_models) == 1 else None
        actual_provider_route = next(iter(image_provider_routes)) if provider_provenance_complete and len(image_provider_routes) == 1 else None
        probe: dict[str, Any] = {}
        try:
            raw_probe = self.artifacts.read_json(session_id, "audio-probe.json")
            if isinstance(raw_probe, dict):
                probe = raw_probe
        except (ArtifactError, TypeError, ValueError):
            probe = {}
        manifest = {
            "version": 1,
            "visual_review_required": session["visual_review_required"],
            "session_id": session_id,
            "state": session.get("state"),
            "attempt": session.get("attempt"),
            "created_at": session.get("created_at"),
            "updated_at": session.get("updated_at"),
            "finished_at": session.get("finished_at"),
            "error": {"code": session.get("error_code"), "message": session.get("error_message")} if session.get("error_code") else None,
            "source": {"filename": session.get("source_filename"), "path": session.get("source_path"), "sha256": session.get("source_sha256")},
            "source_identity": get_source_identity(),
            "audio_probe": probe,
            "model": session.get("model"),
            "reasoning_effort": session.get("reasoning_effort"),
            "genre": session.get("genre") or "education",
            "render_options": {"transition": self._render_transition(session)},
            "genre_module": ((plan or {}).get("plan") or {}).get("genre_module"),
            "image_generation": {
                "model": GPT_IMAGE_MODEL,
                "provider_model": actual_provider_model,
                "route": actual_provider_route,
                "provider_models": sorted(image_provider_models),
                "provider_routes": sorted(image_provider_routes),
                "provider_consistent": bool(
                    provider_provenance_complete
                    and image_provider_models and image_provider_routes
                    and len(image_provider_models) == 1
                    and len(image_provider_routes) == 1
                ),
                "quality_by_template": dict(TEMPLATE_QUALITY),
                "canvas": {"width": CANVAS["width"], "height": CANVAS["height"]},
                "size": IMAGE_GENERATION_SIZE,
            },
            "transcription": {key: transcription.get(key) for key in ("model", "provider", "language", "device", "duration_seconds", "segment_count", "completed_seconds", "chunk_index", "artifact_path", "artifact_sha256", "status")} if transcription else None,
            "transcription_selection": {
                "language": session.get("transcription_language"),
                "provider_order": session.get("transcription_provider_order") or [],
                "provider_used": session.get("transcription_provider_used"),
                "provider_attempts": session.get("transcription_provider_attempts") or [],
            },
            "plan": {key: plan.get(key) for key in ("model", "reasoning_effort", "schema_version", "artifact_path", "artifact_sha256", "image_map_path", "image_map_sha256", "slide_count", "status", "attempt", "request_key", "transcript_sha256")} if plan else None,
            "contract": {
                "planner_contract_version": PLANNER_CONTRACT_VERSION,
                "planner_schema_version": PLANNER_CONTRACT_VERSION,
                "attempt": session.get("attempt"),
                "stage1_outline": "outline.json",
                "stage1_outline_markdown": "outline.md",
                "stage2_plan": "plan.md",
                "stage2_plan_format": PLAN_ARTIFACT_FORMAT,
                "stage2_image_map": "images.json",
                "stage3_visual_review": "required_before_compile" if session["visual_review_required"] else "not_requested",
                "plan_sha256": plan.get("artifact_sha256") if plan else None,
                "image_map_sha256": plan.get("image_map_sha256") if plan else None,
                "image_set_sha256": image_set_digest,
            },
            "images": [{key: image.get(key) for key in ("number", "image_path", "preview_path", "preview_sha256", "preview_index", "outline_node_id", "source_segment_ids", "model", "quality", "provider_request_id", "provider_model", "provider_route", "width", "height", "sha256", "status", "attempts")} for image in images],
            "compilation": {key: compilation.get(key) for key in ("output_path", "duration_seconds", "width", "height", "fps", "audio_codec", "video_codec", "bytes", "sha256", "status")} if compilation else None,
            "visual_review": {key: visual_review.get(key) for key in ("image_map_sha256", "image_set_sha256", "checks", "frame_evidence", "attestation", "status", "score", "reviewer", "notes", "created_at", "updated_at")} if visual_review else None,
            "artifacts": {
                "input": session.get("source_path"),
                "audio_probe": "audio-probe.json",
                "transcript": "transcript.json" if transcription else None,
                "outline_preflight": "outline-preflight.json" if self.artifacts.exists(session_id, "outline-preflight.json") else None,
                "transcript_outline": "outline.json" if self.artifacts.exists(session_id, "outline.json") else None,
                "transcript_outline_markdown": "outline.md" if self.artifacts.exists(session_id, "outline.md") else None,
                "claim_extraction": "claim-extraction.json" if self.artifacts.exists(session_id, "claim-extraction.json") else None,
                "plan": "plan.md" if plan and plan.get("status") == "complete" else None,
                "image_map": "images.json" if plan and plan.get("status") == "complete" else None,
                "analysis_context": "analysis_context.json" if self.artifacts.exists(session_id, "analysis_context.json") else None,
                "video": "video.mp4" if compilation and compilation.get("status") == "complete" else None,
            },
        }
        manifest["artifact_locations"] = {
            name: self.artifacts.resolve_path(session_id, name).relative_to(
                self.artifacts.session_dir(session_id)).as_posix()
            for name in manifest["artifacts"].values() if name
        }
        self.artifacts.write_json(session_id, "manifest.json", manifest)

    def _transition(self, session_id: str, state: str, *, lease_id: str, attempt: int) -> dict[str, Any]:
        session = self.store.transition(session_id, state, lease_id=lease_id)
        self.events.emit(session_id, stage=state, kind="stage_started", attempt=attempt)
        return session

    def _artifact_path(self, session_id: str, relative_name: str) -> Path:
        return self.artifacts.resolve_path(session_id, relative_name)

    def _source_path(self, session: dict[str, Any]) -> Path:
        session_id = str(session["id"])
        relative = str(session.get("source_path") or "")
        path = self._artifact_path(session_id, relative)
        try:
            self.artifacts.verify(session_id, relative, str(session.get("source_sha256") or ""))
        except ArtifactValidationError as exc:
            raise PipelineError("The retained source audio is missing or has changed since upload.") from exc
        return path

    def _ensure_probe(self, session: dict[str, Any], *, cancel_event: threading.Event) -> dict[str, Any]:
        session_id = str(session["id"])
        self._check_cancel(session_id, cancel_event)
        # Verify the immutable source before trusting a persisted probe. A
        # probe is metadata, never permission to use a changed audio file.
        source = self._source_path(session)
        try:
            value = self.artifacts.read_json(session_id, "audio-probe.json")
            if isinstance(value, dict) and float(value.get("duration_seconds") or 0) > 0:
                return value
        except (ArtifactError, TypeError, ValueError, OverflowError):
            pass
        try:
            probe = probe_audio(
                source,
                timeout_seconds=min(60.0, self.settings.job_timeout_seconds),
                max_duration_seconds=self.settings.max_audio_duration_seconds,
            )
        except AudioProbeError:
            raise
        self._check_cancel(session_id, cancel_event)
        self.artifacts.write_json(session_id, "audio-probe.json", probe)
        self.events.emit(session_id, stage="inspecting", kind="audio_probed", **probe)
        return probe

    def _reusable_transcript(self, session: dict[str, Any], *, duration: float) -> dict[str, Any] | None:
        session_id = str(session["id"])
        row = self.store.get_transcription(session_id)
        if not row or row.get("status") != "complete" or not row.get("artifact_sha256"):
            return None
        relative = str(row.get("artifact_path") or "transcript.json")
        try:
            self.artifacts.verify(session_id, relative, str(row["artifact_sha256"]))
            raw = self.artifacts.read_json(session_id, relative)
            if not isinstance(raw, dict):
                return None
            transcript = canonical_transcript(raw, duration_seconds=duration)
        except (ArtifactError, ArtifactValidationError, TranscriptValidationError, TypeError, ValueError, OverflowError):
            return None
        if transcript.get("timing_granularity") != "segment":
            return None
        cadence = pacing_policy_for(session.get("genre") or "education", duration)
        if _word_timing_exceeds_frame_cadence(transcript, cadence.maximum_seconds):
            self.events.emit(
                session_id, stage="transcribing", kind="transcript_rejected_for_reuse",
                reason="a word timestamp exceeds the selected frame cadence",
            )
            return None
        return transcript

    def _ensure_transcript(self, session: dict[str, Any], *, duration: float, attempt: int,
                           lease_id: str, cancel_event: threading.Event) -> dict[str, Any]:
        session_id = str(session["id"])
        self._transition(session_id, "transcribing", lease_id=lease_id, attempt=attempt)
        transcript = self._reusable_transcript(session, duration=duration)
        if transcript is not None:
            self.events.emit(session_id, stage="transcribing", kind="reused", segment_count=len(transcript["segments"]))
            row = self.store.get_transcription(session_id) or {}
            self.store.update_hashes(session_id, transcript_sha256=str(row.get("artifact_sha256") or ""))
            return transcript
        self._check_cancel(session_id, cancel_event)
        source = self._source_path(session)
        cadence = pacing_policy_for(session.get("genre") or "education", duration)
        result = transcribe_session(
            session_id=session_id, audio_path=source, duration_seconds=duration,
            attempt=attempt, settings=self.settings, store=self.store,
            artifacts=self.artifacts, emit=lambda stage, kind, **payload: self._emit(session_id, stage, kind, **payload), cancel_event=cancel_event,
            language=str(session.get("transcription_language") or "hindi"),
            provider_order=list(session.get("transcription_provider_order") or []),
            maximum_word_seconds=cadence.maximum_seconds,
        )
        timing_issues = _word_timing_exceeds_frame_cadence(
            result.transcript, cadence.maximum_seconds,
        )
        if timing_issues:
            raise TranscriptionError(
                "Speech recognition produced a word timestamp longer than the selected frame cadence; "
                f"planning was stopped before repeated outline repairs. First issue: {timing_issues[0]}"
            )
        self.store.update_hashes(session_id, transcript_sha256=result.artifact_sha256)
        self.events.emit(session_id, stage="transcribing", kind="committed", segment_count=result.segment_count, transcript_sha256=result.artifact_sha256)
        return result.transcript

    def _ensure_plan(self, session: dict[str, Any], *, transcript: dict[str, Any], attempt: int,
                     lease_id: str, cancel_event: threading.Event) -> tuple[dict[str, Any], dict[str, Any], str, str]:
        session_id = str(session["id"])
        self._transition(session_id, "planning", lease_id=lease_id, attempt=attempt)
        refreshed = self.store.get_session(session_id) or session
        self._check_cancel(session_id, cancel_event)
        row = self.store.get_plan(session_id)
        can_reuse = bool(
            row
            and row.get("status") == "complete"
            and row.get("artifact_sha256")
            and row.get("image_map_sha256")
            and str(refreshed.get("plan_sha256") or "") == str(row.get("artifact_sha256") or "")
            and str(refreshed.get("image_map_sha256") or "") == str(row.get("image_map_sha256") or "")
        )
        if can_reuse:
            self.events.emit(
                session_id, stage="planning", kind="reused",
                plan_sha256=str(row["artifact_sha256"]),
                image_map_sha256=str(row["image_map_sha256"]),
                resume_stage="generating_images",
            )
        else:
            self.planning_service.run(
                session=refreshed, transcript=transcript, attempt=attempt,
                emit=lambda stage, kind, **payload: self._emit(session_id, stage, kind, **payload), cancel_event=cancel_event,
            )
            row = self.store.get_plan(session_id)
        if not row or row.get("status") != "complete" or not row.get("artifact_sha256") or not row.get("image_map_sha256"):
            raise PipelineError("The validated slide plan was not durably committed.")
        plan_hash = str(row["artifact_sha256"])
        image_map_hash = str(row["image_map_sha256"])
        try:
            self.artifacts.verify(session_id, "plan.md", plan_hash)
            plan_document = self.artifacts.read_json(session_id, "plan.md")
            if not isinstance(plan_document, dict):
                raise ValueError("plan.md is not a JSON object")
            expected_language = _transcript_language(
                str(session.get("transcription_language") or "hindi"), transcript,
            )
            segment_ids = [
                int(item["id"]) for item in transcript.get("segments", [])
                if isinstance(item, dict) and isinstance(item.get("id"), int)
            ]
            outline_document = self.artifacts.read_json(session_id, "outline.json")
            outline = validate_outline(
                outline_document, duration_seconds=float(transcript["duration_seconds"]),
                segment_ids=segment_ids, expected_language=expected_language,
                enforce_pacing=True, genre=str(session.get("genre") or "education"),
                transcript_segments=transcript.get("segments") or [],
            )
            outline_nodes = {
                node["id"]: node
                for section in outline["sections"]
                for node in section["nodes"]
            }
            claim_document = self.artifacts.read_json(session_id, "claim-extraction.json")
            quarantined_node_ids = {
                str(value) for value in (claim_document.get("quarantined_node_ids") or [])
                if str(value)
            }
            for item in claim_document.get("quarantined_nodes") or []:
                if isinstance(item, dict) and item.get("outline_node_id"):
                    quarantined_node_ids.add(str(item["outline_node_id"]))
            claims = validate_claim_extraction(
                claim_document, outline_nodes=outline_nodes,
                segment_ids=segment_ids, expected_language=expected_language,
                transcript_segments=transcript.get("segments"),
                excluded_node_ids=quarantined_node_ids,
            )
            claim_artifact = self.artifacts.verify(session_id, "claim-extraction.json")
            claim_artifact_sha256 = str(claim_artifact["sha256"])
            claim_map = {
                item["outline_node_id"]: list(item["statements"])
                for item in claims["claims"]
            }
            plan_document = validate_plan(
                plan_document, duration_seconds=float(transcript["duration_seconds"]),
                segment_ids=segment_ids, expected_language=expected_language,
                outline_nodes=outline_nodes, claim_map=claim_map,
                excluded_node_ids=quarantined_node_ids,
                genre=str(session.get("genre") or "education"),
                enforce_pacing=True,
                transcript_segments=transcript.get("segments") or [],
            )
            if str(plan_document.get("claim_extraction_sha256") or "") != claim_artifact_sha256:
                raise ValueError("plan.md is not bound to the committed claim extraction")
            self.artifacts.verify(session_id, "images.json", image_map_hash)
            image_map = self.artifacts.read_json(session_id, "images.json")
            if not isinstance(image_map, dict):
                raise ImageMapValidationError("images.json is not an object.")
            if str(image_map.get("claim_extraction_sha256") or "") != claim_artifact_sha256:
                raise ValueError("images.json is not bound to the committed claim extraction")
            render_context_ref = image_map.get("render_context")
            if not isinstance(render_context_ref, dict):
                raise ValueError("images.json has no session render context reference")
            context_path = str(render_context_ref.get("path") or "").strip()
            context_hash = str(render_context_ref.get("sha256") or "")
            if context_path != "render-context.json" or len(context_hash) != 64:
                raise ValueError("images.json has an invalid session render context reference")
            context_artifact = self.artifacts.verify(session_id, context_path, context_hash)
            context_document = self.artifacts.read_json(session_id, context_path)
            if not isinstance(context_document, dict) or not str(context_document.get("text") or "").strip():
                raise ValueError("render-context.json has no provider instruction text")
            if str(context_document.get("text_sha256") or "") != hashlib.sha256(str(context_document["text"]).encode("utf-8")).hexdigest():
                raise ValueError("render-context.json text hash does not match its content")
            validate_image_map(
                image_map, session_id=session_id, duration_seconds=float(transcript["duration_seconds"]),
                require_render_context=True, enforce_pacing=True,
                transcript_segments=transcript.get("segments") or [],
            )
            if str(session.get("genre") or "education").strip().casefold() == "cinematic-storyboard":
                lock_ref = image_map.get("cinematic_lock")
                if not isinstance(lock_ref, dict) or lock_ref.get("path") != CINEMATIC_LOCK_MANIFEST_PATH:
                    raise ValueError("The cinematic lock manifest is not committed before image generation.")
                manifest_artifact_sha = str(lock_ref.get("artifact_sha256") or "")
                manifest_artifact = self.artifacts.verify(
                    session_id, CINEMATIC_LOCK_MANIFEST_PATH, manifest_artifact_sha,
                )
                manifest = self.artifacts.read_json(session_id, CINEMATIC_LOCK_MANIFEST_PATH)
                if not isinstance(manifest, dict) or str(manifest.get("manifest_sha256") or "") != str(lock_ref.get("sha256") or ""):
                    raise ValueError("The cinematic lock manifest semantic hash is stale.")
                if str(manifest.get("transcript_sha256") or "") != str(session.get("transcript_sha256") or ""):
                    raise ValueError("The cinematic lock manifest is bound to a different transcript.")
                revisions: dict[str, dict[str, Any]] = {}
                for slide in image_map["slides"]:
                    continuity = slide.get("cinematic_continuity") or {}
                    if not cinematic_manifest_reference_matches(continuity, str(manifest["manifest_sha256"])):
                        raise ValueError("The cinematic slide references an unbound continuity manifest.")
                    path = str(continuity["manifest_path"])
                    effective_manifest = manifest
                    if path != CINEMATIC_LOCK_MANIFEST_PATH:
                        self.artifacts.verify(session_id, path, str(continuity["manifest_artifact_sha256"]))
                        if path not in revisions:
                            revision = self.artifacts.read_json(session_id, path)
                            validate_cinematic_annotation_revision(revision, manifest=manifest)
                            revisions[path] = revision
                        effective_manifest = revisions[path]
                    validate_cinematic_slide_projection(slide, manifest=effective_manifest, manifest_path=path)
                for entity in [*(manifest.get("characters") or []), *(manifest.get("locations") or [])]:
                    sheet = entity.get("sheet") if isinstance(entity, dict) and isinstance(entity.get("sheet"), dict) else {}
                    sheet_path = str(sheet.get("path") or "")
                    sheet_sha = str(sheet.get("sha256") or "")
                    if not sheet_path or not sheet_sha:
                        raise ValueError("The cinematic lock manifest contains an incomplete reference sheet.")
                    self.artifacts.verify(session_id, sheet_path, sheet_sha)
                if str(manifest_artifact.get("sha256") or "") != manifest_artifact_sha:
                    raise ValueError("The cinematic lock manifest byte hash could not be verified.")
            if str(image_map.get("genre") or "").strip().casefold() != str(session.get("genre") or "education").strip().casefold():
                raise ValueError("The committed image map does not match the selected session genre.")
        except (ArtifactError, ArtifactValidationError, ImageMapValidationError, TypeError, ValueError) as exc:
            raise PipelineError("The committed slide plan or image map failed validation.") from exc
        self.store.seed_images(
            session_id, [{**slide, "generation_context_sha256": context_hash} for slide in image_map["slides"]], plan_hash=plan_hash,
            model=GPT_IMAGE_MODEL, attempt=attempt,
        )
        self.store.update_hashes(session_id, plan_sha256=plan_hash, image_map_sha256=image_map_hash)
        current_contract = inspect_session_contract(
            store=self.store, artifacts=self.artifacts, session_id=session_id,
        )
        if not current_contract.get("is_current"):
            raise PipelineError("The committed Stage 1/Stage 2 bundle failed the current-contract gate.")
        return plan_document, image_map, plan_hash, image_map_hash

    def _wait_backoff(self, cancel_event: threading.Event, seconds: float) -> None:
        if cancel_event.wait(max(0.0, seconds)):
            raise PipelineCancelled()
        if self._stopping.is_set():
            raise SupervisorStopping()

    def _can_reuse_image(self, session_id: str, slide: dict[str, Any]) -> bool:
        number = int(slide["number"])
        row = self.store.get_image(session_id, number)
        relative = f"images/{number:03d}.png"
        if row and row.get("status") == "complete" and row.get("sha256"):
            try:
                # A hash proves bytes were retained, not that an older row
                # still satisfies the current render canvas. Treat legacy or
                # dimension-mismatched rows as stale so they are regenerated
                # before the compiler gate.
                if (
                    int(row.get("width") or 0) != CANVAS["width"]
                    or int(row.get("height") or 0) != CANVAS["height"]
                ):
                    raise ArtifactValidationError("Stored image dimensions do not match the render canvas.")
                expected_hash = str(slide.get("image_sha256") or "")
                if expected_hash and expected_hash != str(row.get("sha256") or ""):
                    raise ArtifactValidationError("Stored image bytes do not match the committed image map.")
                self.artifacts.verify(session_id, relative, str(row["sha256"]))
                return True
            except (ArtifactError, ArtifactValidationError, TypeError, ValueError, OverflowError):
                pass
        return False

    def _generate_one_image(self, *, session_id: str, slide: dict[str, Any], plan_hash: str,
                            attempt: int, cancel_event: threading.Event,
                            render_context: str) -> dict[str, Any]:
        number = int(slide["number"])
        row = self.store.get_image(session_id, number)
        relative = f"images/{number:03d}.png"
        if self._can_reuse_image(session_id, slide):
            self.events.emit(session_id, stage="generating_images", kind="image_reused", slide_number=number)
            return {"number": number, "status": "complete", "reused": True}
        attempts = int(row.get("attempts") or 0) + 1 if row else 1
        self.store.set_image_status(session_id, number, status="running", attempts=attempts, clear_error=True)
        template = template_for_slide(slide)
        image_quality = quality_for_template(template)
        reference_bytes: list[bytes] = []
        reference_conditioning = False
        continuity = slide.get("cinematic_continuity")
        if isinstance(continuity, dict):
            capability = self.artifacts.read_json(session_id, "cinematic-reference-capability.json")
            capability_status = str(capability.get("status") or "") if isinstance(capability, dict) else ""
            if capability_status == "accepted":
                for reference in continuity.get("reference_images") or []:
                    if not isinstance(reference, dict):
                        continue
                    reference_path = str(reference.get("path") or "")
                    reference_sha = str(reference.get("sha256") or "")
                    if not reference_path or not reference_sha:
                        raise ImageGenerationError("The cinematic slide has an incomplete reference-image lock.")
                    self.artifacts.verify(session_id, reference_path, reference_sha)
                    reference_bytes.append(self.artifacts.read_bytes(session_id, reference_path, max_bytes=20 * 1024 * 1024))
                reference_conditioning = bool(reference_bytes)
        request_key = str((row or {}).get("request_key") or "")
        if not request_key:
            raise ImageGenerationError("The image request has no persisted generation-input binding.")
        update_analysis_context(
            self.artifacts, session_id,
            action={
                "type": "image_request_started",
                "slide_number": number,
                "request_key": request_key,
            },
            updates={
                "current_image": {
                    "slide_number": number,
                    "status": "running",
                    "template": template,
                    "visual_type": slide.get("visual_type"),
                    "transcript_language": slide.get("transcript_language"),
                    "prompt": str(slide.get("image_prompt") or ""),
                },
                "image_request": {
                    "slide_number": number, "request_key": request_key,
                    "outline_node_id": slide.get("outline_node_id"),
                    "template": template,
                    "visual_type": slide.get("visual_type"),
                    "on_image_text": slide.get("on_image_text") or {},
                    "image_prompt": str(slide.get("image_prompt") or ""),
                    "negative_prompt": str(slide.get("negative_prompt") or ""),
                    "provider_input": {
                        "model": GPT_IMAGE_MODEL,
                        "tool": {
                            "type": "image_generation", "model": GPT_IMAGE_MODEL, "partial_images": 2,
                            "quality": image_quality, "size": IMAGE_GENERATION_SIZE,
                            "reference_conditioning": reference_conditioning,
                            "reference_image_count": len(reference_bytes),
                        },
                        "quality": image_quality,
                        "size": IMAGE_GENERATION_SIZE,
                        "route": RESPONSES_IMAGE_GENERATION_ROUTE,
                        "reference_conditioning": reference_conditioning,
                        "reference_image_count": len(reference_bytes),
                    },
                    "status": "running",
                },
            },
        )
        self.events.emit(
            session_id, stage="generating_images", kind="image_started",
            slide_number=number, outline_node_id=slide.get("outline_node_id"),
            source_segment_ids=list(slide.get("source_segment_ids") or []),
            attempt=attempts,
        )

        def on_image_progress(progress: dict[str, Any]) -> None:
            """Persist provider partials so the browser can show real progress."""
            if not isinstance(progress, dict) or progress.get("type") != "partial_image":
                return
            encoded = progress.get("b64_json")
            if not isinstance(encoded, str) or not encoded:
                return
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError, binascii.Error):
                LOGGER.warning(
                    "image_partial_decode_failed session=%s slide=%s",
                    session_id, number,
                )
                return
            if not raw or len(raw) > 20 * 1024 * 1024:
                LOGGER.warning(
                    "image_partial_rejected session=%s slide=%s",
                    session_id, number,
                )
                return
            try:
                partial_index = max(0, int(progress.get("partial_image_index") or 0))
            except (TypeError, ValueError, OverflowError):
                partial_index = 0
            preview_relative = f"images/.preview-{number:03d}.png"
            try:
                prepared_preview = self.image_service.prepare_preview(raw)
                preview = self.artifacts.write_bytes(
                    session_id, preview_relative, prepared_preview["bytes"], max_bytes=20 * 1024 * 1024,
                )
                self.store.set_image_preview(
                    session_id, number, path=preview_relative,
                    sha256=str(preview["sha256"]), index=partial_index,
                )
                provider_request_id = str(progress.get("request_id") or "") or None
                self.events.emit(
                    session_id, stage="generating_images", kind="image_partial",
                    slide_number=number, partial_image_index=partial_index,
                    preview_path=preview_relative,
                    preview_sha256=preview["sha256"],
                    provider_request_id=provider_request_id,
                )
                update_analysis_context(
                    self.artifacts, session_id,
                    action={
                        "type": "image_partial",
                        "slide_number": number,
                        "partial_image_index": partial_index,
                        "preview_path": preview_relative,
                        "preview_sha256": preview["sha256"],
                    },
                    updates={
                        "current_image": {
                            "slide_number": number, "status": "running",
                            "preview_path": preview_relative,
                            "preview_sha256": preview["sha256"],
                            "partial_image_index": partial_index,
                        },
                        "artifacts": {"latest_image_preview": preview_relative},
                        "image_request": {
                            "slide_number": number, "status": "running",
                            "preview_path": preview_relative,
                            "preview_sha256": preview["sha256"],
                            "partial_image_index": partial_index,
                        },
                    },
                )
            except (ArtifactError, ArtifactValidationError, OSError, RuntimeError):
                # A preview is an optional projection. Never turn a valid
                # provider response into a failed image because its preview
                # write was interrupted.
                LOGGER.warning(
                    "image_partial_persist_failed session=%s slide=%s",
                    session_id, number,
                )

        last_error: ImageGenerationError | None = None
        active_slide = dict(slide)
        active_request_key = request_key
        for provider_attempt in range(3):
            self._check_cancel(session_id, cancel_event)
            try:
                response = self.image_service.generate(
                    session_id=session_id, slide=active_slide, plan_hash=plan_hash,
                    attempt=attempt,
                    cancel_event=cancel_event,
                    on_progress=on_image_progress,
                    render_context=render_context,
                    reference_images=reference_bytes,
                    request_key_override=active_request_key,
                )
                prepared = self.image_service.prepare_artifact(response, slide=active_slide)
                provider_model = str(prepared.get("provider_model") or "").strip()
                provider_route = str(prepared.get("route") or "").strip()
                if provider_model != GPT_IMAGE_MODEL or provider_route != RESPONSES_IMAGE_GENERATION_ROUTE:
                    raise ImageGenerationError(
                        "The image provider did not return current model and route provenance."
                    )
                self._check_cancel(session_id, cancel_event)
                artifact = self.artifacts.write_bytes(session_id, relative, prepared["bytes"], max_bytes=20 * 1024 * 1024)
                self.store.set_image_status(
                    session_id, number, status="complete", sha256=str(artifact["sha256"]),
                    provider_request_id=prepared.get("provider_request_id"),
                    provider_model=provider_model, provider_route=provider_route,
                    width=int(prepared["width"]), height=int(prepared["height"]), clear_error=True,
                )
                try:
                    self.artifacts.remove_if_exists(session_id, f"images/.preview-{number:03d}.png")
                except ArtifactError:
                    # A preview is optional progress state; never turn a
                    # committed final frame into a failed frame during cleanup.
                    LOGGER.warning("image_preview_cleanup_failed session=%s slide=%s", session_id, number)
                self.events.emit(
                    session_id, stage="generating_images", kind="image_committed",
                    slide_number=number, bytes=int(artifact["bytes"]),
                    sha256=artifact["sha256"],
                    outline_node_id=slide.get("outline_node_id"),
                    source_segment_ids=list(slide.get("source_segment_ids") or []),
                    provider_model=provider_model,
                    provider_route=provider_route,
                )
                generated = [
                    {
                        "slide_number": item.get("number"),
                        "path": item.get("image_path"),
                        "sha256": item.get("sha256"),
                        "source_segment_ids": list(item.get("source_segment_ids") or []),
                        "status": item.get("status"),
                    }
                    for item in self.store.list_images(session_id)
                    if item.get("status") == "complete"
                ]
                update_analysis_context(
                    self.artifacts, session_id,
                    action={"type": "image_committed", "slide_number": number, "artifact": f"images/{number:03d}.png", "sha256": artifact["sha256"]},
                    updates={
                        "generated_images": generated,
                        "artifacts": {"images": [item["path"] for item in generated if item.get("path")]},
                        "current_image": {"slide_number": number, "status": "complete"},
                        "image_request": {
                             "slide_number": number, "status": "complete",
                             "image_path": relative, "sha256": artifact["sha256"],
                             "provider_request_id": prepared.get("provider_request_id"),
                             "provider_model": provider_model,
                             "route": provider_route,
                        },
                    },
                )
                return {"number": number, "status": "complete", "reused": False}
            except ImageRateLimited as exc:
                last_error = exc
                if provider_attempt < 2:
                    reset = float(exc.reset_at or 0.0)
                    wait_seconds = max(0.5, min(5.0, reset - time.time())) if reset > time.time() else 1.0
                    self.events.emit(session_id, stage="generating_images", kind="rate_limited", slide_number=number, retry_in_seconds=wait_seconds)
                    self._wait_backoff(cancel_event, wait_seconds)
                    continue
                break
            except ImageAspectRatioError as exc:
                last_error = exc
                if provider_attempt < 2:
                    self.events.emit(
                        session_id, stage="generating_images", kind="image_aspect_rejected",
                        slide_number=number, retry_attempt=provider_attempt + 1,
                        error_message=_safe_error_message(exc),
                    )
                    correction = "\nASPECT RATIO CORRECTION: previous output was not 16:9; return strictly 1536x864 16:9 landscape."
                    base_prompt = str(slide.get("image_prompt") or "")
                    active_slide = {
                        **slide,
                        "image_prompt": (base_prompt[:15800] + correction)[:16000],
                    }
                    active_request_key = f"{request_key}:aspect-{provider_attempt + 1}"
                    continue
                break
            except ImageQuotaExceeded as exc:
                last_error = exc
                break
            except ImageGenerationCancelled:
                raise PipelineCancelled()
            except ImageGenerationUnavailable as exc:
                message = _safe_error_message(exc)
                self.store.set_image_status(
                    session_id, number, status="failed", attempts=attempts,
                    error_code=exc.code, error_message=message,
                )
                self.events.emit(session_id, stage="generating_images", kind="image_failed", slide_number=number, error_code=exc.code, error_message=message)
                update_analysis_context(
                    self.artifacts, session_id,
                    action={"type": "image_failed", "slide_number": number, "error_code": exc.code},
                    updates={"image_request": {"slide_number": number, "status": "failed", "error_code": exc.code}},
                )
                return {"number": number, "status": "failed", "error_code": exc.code, "error_message": message}
            except ImageGenerationError as exc:
                last_error = exc
                break
        if last_error is None:
            last_error = ImageGenerationError("The image provider did not return a result.")
        self.store.set_image_status(session_id, number, status="failed", attempts=attempts, error_code=last_error.code, error_message=_safe_error_message(last_error))
        self.events.emit(session_id, stage="generating_images", kind="image_failed", slide_number=number, error_code=last_error.code, error_message=_safe_error_message(last_error))
        update_analysis_context(
            self.artifacts, session_id,
            action={"type": "image_failed", "slide_number": number, "error_code": last_error.code},
            updates={"image_request": {"slide_number": number, "status": "failed", "error_code": last_error.code}},
        )
        return {"number": number, "status": "failed", "error_code": last_error.code, "error_message": _safe_error_message(last_error)}

    def _finalize_image_map(self, *, session_id: str, image_map: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """Publish the exact generated-frame hashes before Stage 3 review."""

        rows = {int(item["number"]): item for item in self.store.list_images(session_id)}
        finalized = {**image_map, "slides": []}
        for raw_slide in list(image_map.get("slides") or []):
            slide = dict(raw_slide)
            number = int(slide["number"])
            row = rows.get(number)
            if not row or row.get("status") != "complete" or not row.get("sha256"):
                raise PipelineError(f"Image {number} is not complete enough to finalize the image map.")
            if str(row.get("image_path") or "") != str(slide.get("image") or ""):
                raise PipelineError(f"Image {number} path does not match the image map.")
            slide["image_sha256"] = str(row["sha256"])
            finalized["slides"].append(slide)
        context_required = isinstance(finalized.get("render_context"), dict)
        transcript = self.artifacts.read_json(session_id, "transcript.json")
        transcript_segments = transcript.get("segments") if isinstance(transcript, dict) else []
        validate_image_map(
            finalized, session_id=session_id,
            duration_seconds=float(finalized["audio_duration_seconds"]),
            require_image_hashes=True,
            require_render_context=context_required, enforce_pacing=True,
            transcript_segments=transcript_segments,
        )
        artifact = self.artifacts.write_json_validated(
            session_id, "images.json", finalized,
            validator=lambda value: validate_image_map(
                value, session_id=session_id,
                duration_seconds=float(finalized["audio_duration_seconds"]),
                require_image_hashes=True,
                require_render_context=context_required, enforce_pacing=True,
                transcript_segments=transcript_segments,
            ),
        )
        map_hash = str(artifact["sha256"])
        self.store.update_plan_image_map_hash(session_id, map_hash)
        self.store.update_hashes(session_id, image_map_sha256=map_hash)
        return finalized, map_hash

    def _ensure_images(self, *, session_id: str, image_map: dict[str, Any], plan_hash: str,
                       attempt: int, lease_id: str, cancel_event: threading.Event) -> tuple[dict[str, Any], str] | None:
        self._transition(session_id, "generating_images", lease_id=lease_id, attempt=attempt)
        slides = list(image_map["slides"])
        try:
            # Check account-level admission before creating one request per
            # slide.  Without this boundary a depleted subscription window is
            # misreported as N independent provider failures and the UI looks
            # like the worker has gone blank or stalled.
            # Compilation of verified commits is local work, not admission to
            # the image provider. Only missing/stale images need its quota.
            if not all(self._can_reuse_image(session_id, slide) for slide in slides):
                self.image_service.preflight()
        except (ImageRateLimited, ImageQuotaExceeded, ImageGenerationUnavailable, ImageGenerationError) as exc:
            message = _safe_error_message(exc)
            self.store.set_error(
                session_id, code=exc.code, message=message,
                state="failed", lease_id=lease_id,
            )
            self.events.emit(
                session_id, stage="generating_images", kind="provider_limits" if isinstance(exc, (ImageRateLimited, ImageQuotaExceeded)) else "failed",
                error_code=exc.code, error_message=message,
            )
            return
        try:
            render_context_document = self.artifacts.read_json(session_id, "render-context.json")
        except (ArtifactError, TypeError, ValueError):
            render_context_document = {}
        if not isinstance(render_context_document, dict):
            render_context_document = {}
        render_context_text = str(render_context_document.get("text") or "")
        results: list[dict[str, Any]] = []
        quota_failure: dict[str, Any] | None = None
        pending_slides = iter(slides)
        with ThreadPoolExecutor(max_workers=self.settings.image_workers, thread_name_prefix="audio2video-image") as executor:
            futures: dict[Future[Any], int] = {}
            while True:
                self._check_cancel(session_id, cancel_event)
                # Keep only active calls in the executor, not the whole deck.
                # An account-wide quota result stops admission; already-active
                # calls finish normally so their valid commits are retained.
                while quota_failure is None and len(futures) < self.settings.image_workers:
                    slide = next(pending_slides, None)
                    if slide is None:
                        break
                    future = executor.submit(
                        self._generate_one_image, session_id=session_id, slide=slide,
                        plan_hash=plan_hash, attempt=attempt, cancel_event=cancel_event,
                        render_context=render_context_text,
                    )
                    futures[future] = int(slide["number"])
                if not futures:
                    break
                finished, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in finished:
                    del futures[future]
                    result = future.result()
                    results.append(result)
                    if result.get("error_code") == "image_quota_exhausted":
                        quota_failure = result
        if quota_failure is not None:
            has_completed = any(row.get("status") == "complete" for row in self.store.list_images(session_id))
            message = str(quota_failure["error_message"])
            self.store.set_error(
                session_id, code="image_quota_exhausted", message=message,
                state="partial" if has_completed else "failed", lease_id=lease_id,
            )
            self.events.emit(
                session_id, stage="generating_images", kind="provider_limits",
                error_code="image_quota_exhausted", error_message=message,
                unattempted_slides=len(slides) - len(results),
            )
            return None
        failed = [item for item in results if item.get("status") != "complete"]
        if failed:
            message = f"{len(failed)} of {len(slides)} image artifacts could not be generated."
            detail = next(
                (str(item.get("error_message") or "").strip() for item in failed
                 if str(item.get("error_message") or "").strip()),
                "",
            )
            full_message = f"{message} {detail}".strip()
            all_unavailable = all(
                item.get("error_code") == "image_generation_unavailable"
                for item in failed
            )
            if not results or len(failed) == len(slides):
                code = "image_generation_unavailable" if all_unavailable else "image_generation_failed"
                self.store.set_error(
                    session_id, code=code, message=full_message,
                    state="failed", lease_id=lease_id,
                )
                self.events.emit(
                    session_id, stage="generating_images", kind="failed",
                    error_code=code, error_message=full_message,
                )
                return
            self.store.set_error(
                session_id, code="image_generation_partial", message=full_message,
                state="partial", lease_id=lease_id,
            )
            self.events.emit(
                session_id, stage="generating_images", kind="partial",
                failed_slides=[int(item["number"]) for item in failed],
                error_message=full_message,
            )
            return None
        return self._finalize_image_map(session_id=session_id, image_map=image_map)

    def _render_transition(self, session: dict[str, Any]) -> str:
        session_id = str(session["id"])
        options: dict[str, Any] = {}
        if self.artifacts.exists(session_id, "render-options.json"):
            document = self.artifacts.read_json(session_id, "render-options.json")
            if not isinstance(document, dict) or document.get("genre") != session.get("genre"):
                raise CompilerError("The session render options do not match its selected genre.")
            options = document
        try:
            return resolve_transition(str(session.get("genre") or "education"), options.get("transition"))
        except ValueError as exc:
            raise CompilerError(str(exc)) from exc

    def _reusable_compilation(self, *, session_id: str, image_map_hash: str,
                              duration: float, image_map: dict[str, Any],
                              transition: str) -> dict[str, Any] | None:
        row = self.store.get_compilation(session_id)
        if (not row or row.get("status") != "complete" or row.get("image_map_sha256") != image_map_hash
                or not row.get("sha256") or not str(row.get("command_fingerprint") or "").startswith(f"transition:{transition}:")):
            return None
        try:
            for slide in image_map.get("slides") or []:
                image = self.store.get_image(session_id, int(slide["number"]))
                if not image or str(image.get("sha256") or "") != str(slide.get("image_sha256") or ""):
                    return None
                self.artifacts.verify(session_id, str(slide["image"]), str(slide["image_sha256"]))
            self.artifacts.verify(session_id, "video.mp4", str(row["sha256"]))
            facts = probe_compiled_video(self._artifact_path(session_id, "video.mp4"), expected_duration=duration)
        except (ArtifactError, ArtifactValidationError, CompilerError, OSError, ValueError, TypeError):
            return None
        return {**facts, "path": "video.mp4", "sha256": str(row["sha256"]), "command_fingerprint": str(row.get("command_fingerprint") or "")}

    def _compile(self, *, session: dict[str, Any], image_map: dict[str, Any], image_map_hash: str,
                 duration: float, attempt: int, lease_id: str, cancel_event: threading.Event) -> None:
        session_id = str(session["id"])
        self._transition(session_id, "compiling", lease_id=lease_id, attempt=attempt)
        expected_image_hashes = {
            int(item["number"]): str(item["sha256"])
            for item in self.store.list_images(session_id)
            if item.get("status") == "complete" and item.get("sha256")
        }
        transition = self._render_transition(session)
        reused = self._reusable_compilation(
            session_id=session_id, image_map_hash=image_map_hash,
            duration=duration, image_map=image_map, transition=transition,
        )
        if reused is not None:
            self.store.update_hashes(session_id, video_sha256=str(reused["sha256"]))
            self.events.emit(session_id, stage="compiling", kind="reused", duration_seconds=reused["duration_seconds"], video_sha256=reused["sha256"])
            self.store.transition(session_id, "completed", lease_id=lease_id)
            self.events.emit(session_id, stage="pipeline", kind="completed", video_path="video.mp4", video_sha256=reused["sha256"], duration_seconds=reused["duration_seconds"])
            return
        self.store.upsert_compilation(
            session_id, image_map_sha256=image_map_hash, command_fingerprint="pending",
            output_path="video.mp4", status="running", attempt=attempt,
        )
        self._check_cancel(session_id, cancel_event)
        source = self._source_path(session)
        transcript_document = self.artifacts.read_json(session_id, "transcript.json")
        transcript_segments = (
            transcript_document.get("segments")
            if isinstance(transcript_document, dict)
            else None
        )
        result = compile_session(
            session_id=session_id, audio_path=source, duration_seconds=duration,
            artifacts=self.artifacts, settings=self.settings, image_map=image_map,
            expected_image_hashes=expected_image_hashes,
            cancel_event=cancel_event,
            transcript_segments=transcript_segments,
            transition_style=transition,
        )
        self.store.upsert_compilation(
            session_id, image_map_sha256=image_map_hash,
            command_fingerprint=str(result["command_fingerprint"]), output_path="video.mp4",
            status="complete", attempt=attempt, duration_seconds=float(result["duration_seconds"]),
            width=int(result["width"]), height=int(result["height"]), fps=str(result["fps"]),
            audio_codec=str(result["audio_codec"]), video_codec=str(result["video_codec"]),
            bytes_size=int(result["bytes"]), sha256=str(result["sha256"]),
        )
        self.store.update_hashes(session_id, video_sha256=str(result["sha256"]))
        self.events.emit(session_id, stage="compiling", kind="committed", **{key: result[key] for key in ("path", "sha256", "bytes", "duration_seconds", "width", "height", "fps", "audio_codec", "video_codec")})
        self.store.transition(session_id, "completed", lease_id=lease_id)
        self.events.emit(session_id, stage="pipeline", kind="completed", video_path="video.mp4", video_sha256=result["sha256"], duration_seconds=result["duration_seconds"])

    def _prepare_visual_review(self, *, session: dict[str, Any], image_map_hash: str,
                               image_set_hash: str, images: list[dict[str, Any]],
                               lease_id: str, attempt: int) -> bool:
        """Pause only when this session explicitly requires a visual review."""
        session_id = str(session["id"])
        if not session["visual_review_required"]:
            self.events.emit(
                session_id, stage="generating_images", kind="visual_review_skipped",
                image_map_sha256=image_map_hash, image_set_sha256=image_set_hash,
                message="Visual review was not selected; compiling the verified image set.",
            )
            return True
        review = self.store.get_visual_review(session_id)
        try:
            review_score = float(review.get("score") or 0) if review else 0.0
        except (TypeError, ValueError, OverflowError):
            review_score = 0.0
        frame_evidence_valid = False
        if review:
            try:
                validate_frame_evidence(
                    review.get("frame_evidence"), images,
                    require_all_true=True,
                )
                validate_review_attestation(review.get("attestation"))
                frame_evidence_valid = True
            except (VisualReviewValidationError, TypeError, ValueError, KeyError, OverflowError):
                frame_evidence_valid = False
        review_passed = bool(
            review and review.get("status") == "passed"
            and review.get("image_map_sha256") == image_map_hash
            and review.get("image_set_sha256") == image_set_hash
            and set((review.get("checks") or {})) == set(VISUAL_REVIEW_CHECK_KEYS)
            and all(value is True for value in (review.get("checks") or {}).values())
            and frame_evidence_valid
            and math.isfinite(review_score) and review_score > 80
        )
        if not review_passed:
            self._transition(session_id, "reviewing_images", lease_id=lease_id, attempt=attempt)
            self.store.upsert_visual_review(
                session_id, image_map_sha256=image_map_hash,
                image_set_sha256=image_set_hash, status="pending",
            )
            self.events.emit(
                session_id, stage="reviewing_images", kind="visual_review_required",
                image_map_sha256=image_map_hash, image_count=len(images),
                image_set_sha256=image_set_hash,
                message="All frames are committed. Stage 3 visual review is required before compilation.",
            )
            return False
        self.events.emit(
            session_id, stage="reviewing_images", kind="visual_review_passed",
            image_map_sha256=image_map_hash,
            image_set_sha256=image_set_hash, score=review.get("score"),
        )
        # A review-approved retry re-enters through queued -> generating_images
        # so every current frame is rechecked/reused. Record the durable
        # review boundary again before the compiler advances to render.
        self._transition(session_id, "reviewing_images", lease_id=lease_id, attempt=attempt)
        return True


    def _run_session(self, session_id: str, cancel_event: threading.Event) -> None:
        lease_id = uuid.uuid4().hex
        session = self.store.claim_session(session_id, lease_id, lease_seconds=self.settings.job_timeout_seconds + 120.0)
        if session is None:
            return
        attempt = int(session.get("attempt") or 1)
        try:
            self._check_cancel(session_id, cancel_event)
            self.events.emit(session_id, stage="pipeline", kind="started", attempt=attempt)
            self._transition(session_id, "inspecting", lease_id=lease_id, attempt=attempt)
            probe = self._ensure_probe(session, cancel_event=cancel_event)
            duration = float(probe["duration_seconds"])
            transcript = self._ensure_transcript(session, duration=duration, attempt=attempt, lease_id=lease_id, cancel_event=cancel_event)
            self._check_cancel(session_id, cancel_event)
            plan, image_map, plan_hash, image_map_hash = self._ensure_plan(session, transcript=transcript, attempt=attempt, lease_id=lease_id, cancel_event=cancel_event)
            del plan
            finalized = self._ensure_images(
                session_id=session_id, image_map=image_map, plan_hash=plan_hash,
                attempt=attempt, lease_id=lease_id, cancel_event=cancel_event,
            )
            if finalized is None:
                return
            image_map, image_map_hash = finalized
            latest = self.store.get_session(session_id)
            if latest is None or latest.get("state") != "generating_images":
                return
            images = self.store.list_images(session_id)
            if not images or any(item.get("status") != "complete" for item in images):
                raise PipelineError("Image generation did not commit every required artifact.")
            self._check_cancel(session_id, cancel_event)
            current_contract = inspect_session_contract(
                store=self.store, artifacts=self.artifacts, session_id=session_id,
                require_images=True,
            )
            if not current_contract.get("is_current"):
                raise PipelineError("The generated image set failed the current-contract gate.")
            current_image_set_sha256 = str(current_contract.get("image_set_sha256") or "")
            if not current_image_set_sha256:
                raise PipelineError("The generated image set has no byte fingerprint for Stage 3 review.")
            if not self._prepare_visual_review(
                session=latest, image_map_hash=image_map_hash,
                image_set_hash=current_image_set_sha256, images=images,
                lease_id=lease_id, attempt=attempt,
            ):
                return
            self._compile(session=latest, image_map=image_map, image_map_hash=image_map_hash, duration=duration, attempt=attempt, lease_id=lease_id, cancel_event=cancel_event)
        except SupervisorStopping:
            LOGGER.info("audio2video_worker_stopping session=%s", session_id)
        except (PipelineCancelled, TranscriptionCancelled, CompilerCancelled):
            if not self._stopping.is_set():
                try:
                    self.store.transition(session_id, "cancelled", lease_id=lease_id, allow_recovery=True)
                    self.events.emit(session_id, stage="pipeline", kind="cancelled")
                except (StoreError, OSError) as exc:
                    LOGGER.warning("audio2video_cancel_commit_failed session=%s error_type=%s", session_id, type(exc).__name__)
        except Exception as exc:  # final containment keeps a crashed worker from leaving a ghost session
            LOGGER.exception("audio2video_worker_failed session=%s", session_id)
            if self._stopping.is_set():
                LOGGER.info("audio2video_worker_aborted_on_shutdown session=%s error_type=%s", session_id, type(exc).__name__)
            else:
                code = getattr(exc, "code", "pipeline_failed")
                message = _safe_error_message(exc)
                try:
                    current = self.store.get_session(session_id)
                    failure_stage = str((current or {}).get("state") or "")
                    event_stage = failure_stage if failure_stage in STAGE_NAMES else "pipeline"
                    self.store.set_error(session_id, code=str(code), message=message, state="failed", lease_id=lease_id)
                    if failure_stage == "planning":
                        self.store.set_plan_error(session_id, code=str(code), message=message)
                    self.events.emit(
                        session_id, stage=event_stage, kind="failed",
                        failure_stage=failure_stage or None,
                        error_code=str(code), error_message=message,
                    )
                except (StoreError, OSError) as commit_error:
                    LOGGER.error("audio2video_failure_commit_failed session=%s error_type=%s", session_id, type(commit_error).__name__)
        finally:
            try:
                self._write_manifest(session_id)
            except (ArtifactError, StoreError, OSError, TypeError, ValueError) as exc:
                LOGGER.warning("audio2video_manifest_write_failed session=%s error_type=%s", session_id, type(exc).__name__)
            self.store.release_lease(session_id, lease_id)
