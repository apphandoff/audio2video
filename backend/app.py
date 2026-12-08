"""FastAPI composition root for the local Audio2Video application."""

from __future__ import annotations

from contextlib import asynccontextmanager
from copy import deepcopy
import math
import mimetypes
import json
import logging
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .artifact_store import ArtifactError, ArtifactPathError, ArtifactStore, ArtifactValidationError
from .audio_ingest import AudioIngestError, probe_audio, save_upload
from .audio_store import AudioStore, StoreConflictError, StoreError, TERMINAL_STATES
from .config import Settings, get_settings
from .events import EventRecorder, sse_events
from .youtube_queue import YoutubeQueue
from .session_intake import prepare_session_directory
from .image_generation_service import image_capability
from .jobs import PipelineSupervisor
from .genre_modules import GenreModuleError, list_genre_modules, load_genre_module, module_metadata
from .onboarding import ensure_state, is_first_run_workspace, read_state, write_state
from .planning_service import PLAN_ARTIFACT_FORMAT, PLANNER_CONTRACT_VERSION
from .source_identity import get_source_identity
from .openai_integration import (
    OpenAIAuthController,
    OpenAIIntegrationError,
    auth_status,
    openaimodels,
    rate_limits,
    reasoning_efforts_for_model,
)
from .groq_transcription import check_providers, configured_groq_providers
from .schemas import (
    ImageMapValidationError,
    TranscriptValidationError,
    canonical_transcript,
    validate_image_map,
)
from .session_contract import (
    LEGACY_CONTRACT_STATUS,
    VISUAL_REVIEW_CHECK_KEYS,
    artifact_requires_current_contract,
    inspect_session_contract,
)
from .slide_transitions import TRANSITIONS, resolve_transition
from .visual_review_contract import (
    VisualReviewValidationError,
    validate_frame_evidence,
    validate_review_attestation,
)


LOGGER = logging.getLogger(__name__)


def _build_runtime(settings: Settings) -> tuple[AudioStore, ArtifactStore, EventRecorder, PipelineSupervisor, OpenAIAuthController]:
    store = AudioStore(settings.database_path)
    artifacts = ArtifactStore(settings.output_dir)
    events = EventRecorder(store, artifacts)
    supervisor = PipelineSupervisor(settings=settings, store=store, artifacts=artifacts, events=events)
    auth_controller = OpenAIAuthController(auth_path=settings.openai_auth_file, codex_command=settings.codex_command)
    return store, artifacts, events, supervisor, auth_controller


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    supervisor: PipelineSupervisor = application.state.supervisor
    supervisor.start()
    application.state.youtube.start()
    try:
        yield
    finally:
        application.state.youtube.stop()
        supervisor.stop()
        application.state.auth_controller.close()


settings = get_settings()
store, artifacts, events, supervisor, auth_controller = _build_runtime(settings)
app = FastAPI(title="Audio2Video", version="1.0.0", lifespan=lifespan)
app.state.settings = settings
app.state.store = store
app.state.artifacts = artifacts
app.state.events = events
app.state.supervisor = supervisor
app.state.auth_controller = auth_controller

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.frontend_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Last-Event-ID"],
)

_model_catalog_lock = threading.Lock()
_model_catalog_cache: tuple[float, str | None, dict[str, Any]] | None = None
_model_catalog_refresh_lock = threading.Lock()
_model_catalog_refreshing = False


def _safe_auth_status() -> dict[str, Any]:
    value = auth_status(settings.openai_auth_file)
    # This is a browser-facing status object; no access, refresh, or account
    # credential is ever included beyond the provider's opaque account ID.
    return {key: value[key] for key in value if key not in {"credentialFingerprint"}}


def _invalidate_model_catalog() -> None:
    global _model_catalog_cache
    with _model_catalog_lock:
        _model_catalog_cache = None


def _read_model_catalog(raw_auth: dict[str, Any]) -> dict[str, Any]:
    if not raw_auth.get("authenticated"):
        return {
            "status": str(raw_auth.get("status") or "not_authenticated"),
            "message": str(raw_auth.get("message") or "Connect ChatGPT before using OpenAI models."),
            "models": [],
            "imageGenerationAvailable": False,
        }
    try:
        models = openaimodels(
            auth_path=settings.openai_auth_file,
            codex_command=settings.codex_command,
        )
    except OpenAIIntegrationError as exc:
        return {
            "status": exc.code,
            "message": str(exc),
            "models": [],
            "imageGenerationAvailable": False,
        }
    image_available = any(
        bool(item.get("supportsImageGeneration"))
        for item in models
        if isinstance(item, dict)
    )
    return {
        "status": "ready" if models else "no_entitled_models",
        "message": None if models else "The connected ChatGPT subscription has no model enabled for this application.",
        "models": models,
        "imageGenerationAvailable": image_available,
    }


def _refresh_model_catalog_in_background(fingerprint: str | None) -> None:
    global _model_catalog_cache, _model_catalog_refreshing
    try:
        with _model_catalog_refresh_lock:
            raw_auth = auth_status(settings.openai_auth_file)
            current_fingerprint = str(raw_auth.get("credentialFingerprint") or "") or None
            if current_fingerprint != fingerprint:
                return
            value = _read_model_catalog(raw_auth)
            latest_auth = auth_status(settings.openai_auth_file)
            latest_fingerprint = str(latest_auth.get("credentialFingerprint") or "") or None
            if latest_fingerprint == fingerprint:
                with _model_catalog_lock:
                    _model_catalog_cache = (time.monotonic(), fingerprint, value)
    except Exception as exc:
        LOGGER.warning("openai_model_catalog_refresh_failed error_type=%s", type(exc).__name__)
    finally:
        with _model_catalog_lock:
            _model_catalog_refreshing = False


def _cached_model_catalog() -> dict[str, Any]:
    """Serve fresh/stale catalog data immediately; refresh expired data off-request."""
    global _model_catalog_cache, _model_catalog_refreshing
    raw_auth = auth_status(settings.openai_auth_file)
    fingerprint = str(raw_auth.get("credentialFingerprint") or "") or None
    stale_value: dict[str, Any] | None = None
    schedule_refresh = False
    with _model_catalog_lock:
        cached = _model_catalog_cache
        if cached is not None and cached[1] == fingerprint:
            if time.monotonic() - cached[0] < 45.0:
                return dict(cached[2])
            stale_value = dict(cached[2])
            if not _model_catalog_refreshing:
                _model_catalog_refreshing = True
                schedule_refresh = True
    if stale_value is not None:
        if schedule_refresh:
            try:
                threading.Thread(
                    target=_refresh_model_catalog_in_background,
                    args=(fingerprint,),
                    name="audio2video-model-catalog-refresh",
                    daemon=True,
                ).start()
            except Exception as exc:
                with _model_catalog_lock:
                    _model_catalog_refreshing = False
                LOGGER.warning("openai_model_catalog_refresh_start_failed error_type=%s", type(exc).__name__)
        return stale_value

    # Cold start and credential changes need a fresh catalog. Keep the slow
    # provider call outside the cache lock so health probes remain independent.
    with _model_catalog_refresh_lock:
        raw_auth = auth_status(settings.openai_auth_file)
        fingerprint = str(raw_auth.get("credentialFingerprint") or "") or None
        with _model_catalog_lock:
            cached = _model_catalog_cache
            if (cached is not None and cached[1] == fingerprint
                    and time.monotonic() - cached[0] < 45.0):
                return dict(cached[2])
        value = _read_model_catalog(raw_auth)
        with _model_catalog_lock:
            _model_catalog_cache = (time.monotonic(), fingerprint, value)
        return dict(value)


def _health_model_catalog(auth: dict[str, Any]) -> dict[str, Any]:
    """Read only the in-memory catalog snapshot; /health must never call providers."""
    fingerprint = str(auth.get("credentialFingerprint") or "") or None
    cached = _model_catalog_cache  # Atomic tuple snapshot; deliberately no cache lock.
    if cached is not None and cached[1] == fingerprint:
        return dict(cached[2])
    if not auth.get("authenticated"):
        return {
            "status": str(auth.get("status") or "not_authenticated"),
            "message": str(auth.get("message") or "Connect ChatGPT before using OpenAI models."),
            "models": [],
            "imageGenerationAvailable": False,
        }
    return {
        "status": "checking",
        "message": "The live model catalog is not cached yet; provider discovery runs on the models endpoint.",
        "models": [],
        "imageGenerationAvailable": False,
    }


def _catalog_model(catalog: dict[str, Any], model: str) -> dict[str, Any] | None:
    selected = str(model or "").strip()
    for item in catalog.get("models") or []:
        if isinstance(item, dict) and str(item.get("id") or "") == selected:
            return item
    return None


def _image_capability(catalog: dict[str, Any], auth: dict[str, Any]) -> dict[str, Any]:
    return image_capability(
        authenticated=bool(auth.get("authenticated")),
        provider_available=bool(catalog.get("imageGenerationAvailable")),
        provider_message=str(catalog.get("message") or "") or None,
    )


def _requires_committed_images(state: Any) -> bool:
    """Return whether a public projection must prove the complete frame set."""

    return str(state or "") in {"reviewing_images", "compiling", "completed"}


def _requires_manifest_projection(state: Any) -> bool:
    """Terminal API projections must agree with the durable manifest too."""

    return str(state or "") in {"completed", "partial", "failed", "cancelled"}


# Session detail and artifact routes are polled together by the dashboard. Once
# a run reaches the visual-review boundary, the browser also requests every
# committed frame in a burst. Re-running the complete contract (including a
# byte hash of every frame) independently for each of those requests can
# exhaust the local API's thread pool even though the durable session is
# healthy. Cache one immutable contract result per durable state snapshot and
# collapse concurrent misses to one verifier. Requested files still receive a
# direct byte/hash check below, so this is a throughput guard, not a trust
# shortcut.
_CONTRACT_CACHE_TTL_SECONDS = 2.0
_contract_cache_condition = threading.Condition(threading.RLock())
_contract_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_contract_cache_inflight: set[tuple[Any, ...]] = set()


def _contract_cache_key(
    session_id: str,
    *,
    require_images: bool,
    require_release: bool,
    require_manifest: bool,
    session: dict[str, Any] | None = None,
) -> tuple[Any, ...]:
    snapshot = session if isinstance(session, dict) else store.get_session(session_id)
    if snapshot is None:
        return (str(session_id), "missing", bool(require_images), bool(require_release), bool(require_manifest))

    plan = snapshot.get("plan") if isinstance(snapshot.get("plan"), dict) else store.get_plan(session_id)
    review = snapshot.get("visual_review") if isinstance(snapshot.get("visual_review"), dict) else store.get_visual_review(session_id)
    image_rows: list[dict[str, Any]] = []
    if require_images:
        raw_images = snapshot.get("images") if isinstance(snapshot.get("images"), list) else store.list_images(session_id)
        image_rows = [item for item in raw_images if isinstance(item, dict)]

    image_snapshot = tuple(
        (
            int(item.get("number") or 0),
            str(item.get("status") or ""),
            str(item.get("sha256") or ""),
            int(item.get("width") or 0),
            int(item.get("height") or 0),
            str(item.get("updated_at") or ""),
        )
        for item in sorted(image_rows, key=lambda value: int(value.get("number") or 0))
    )
    return (
        str(session_id),
        str(snapshot.get("state") or ""),
        str(snapshot.get("updated_at") or ""),
        int(snapshot.get("attempt") or 0),
        str(snapshot.get("plan_sha256") or ""),
        str(snapshot.get("image_map_sha256") or ""),
        str(snapshot.get("video_sha256") or ""),
        str((plan or {}).get("artifact_sha256") or ""),
        str((plan or {}).get("image_map_sha256") or ""),
        str((review or {}).get("status") or ""),
        str((review or {}).get("updated_at") or ""),
        bool(require_images),
        bool(require_release),
        bool(require_manifest),
        image_snapshot,
    )


def _cached_session_contract(
    session_id: str,
    *,
    require_images: bool = False,
    require_release: bool = False,
    require_manifest: bool = False,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a contract projection without multiplying expensive hash work."""

    key = _contract_cache_key(
        session_id,
        require_images=require_images,
        require_release=require_release,
        require_manifest=require_manifest,
        session=session,
    )
    while True:
        with _contract_cache_condition:
            cached = _contract_cache.get(key)
            now = time.monotonic()
            if cached is not None and now - cached[0] <= _CONTRACT_CACHE_TTL_SECONDS:
                return deepcopy(cached[1])
            if key not in _contract_cache_inflight:
                _contract_cache_inflight.add(key)
                break
            _contract_cache_condition.wait(timeout=0.25)

    try:
        result = inspect_session_contract(
            store=store,
            artifacts=artifacts,
            session_id=session_id,
            require_images=require_images,
            require_release=require_release,
            require_manifest=require_manifest,
        )
        stored = deepcopy(result)
        with _contract_cache_condition:
            _contract_cache[key] = (time.monotonic(), stored)
            if len(_contract_cache) > 128:
                oldest = min(_contract_cache, key=lambda item: _contract_cache[item][0])
                _contract_cache.pop(oldest, None)
        return deepcopy(stored)
    finally:
        with _contract_cache_condition:
            _contract_cache_inflight.discard(key)
            _contract_cache_condition.notify_all()


def _expected_transcript_language(value: Any) -> str:
    normalized = str(value or "").strip().casefold()
    if normalized in {"hi", "hindi"}:
        return "hindi"
    if normalized in {"en", "english"}:
        return "english"
    raise ValueError("The session has no supported transcript language.")


def _read_committed_transcript(session_id: str, session: dict[str, Any]) -> dict[str, Any]:
    """Read the final transcript only after its row, bytes, and language agree."""

    row = store.get_transcription(session_id)
    if not row or row.get("status") != "complete":
        raise HTTPException(status_code=409, detail={
            "code": "transcript_not_ready",
            "message": "The final transcript is not committed for the current contract.",
        })
    path = str(row.get("artifact_path") or "")
    expected_hash = str(row.get("artifact_sha256") or "")
    if path != "transcript.json" or not expected_hash:
        raise HTTPException(status_code=409, detail={
            "code": "transcript_stale",
            "message": "The committed transcript provenance is incomplete and must be regenerated.",
        })
    try:
        artifacts.verify(session_id, path, expected_hash)
        value = artifacts.read_json(session_id, path)
        duration = float(row.get("duration_seconds") or 0.0)
        if duration <= 0:
            probe = artifacts.read_json(session_id, "audio-probe.json")
            duration = float(probe.get("duration_seconds") or 0.0) if isinstance(probe, dict) else 0.0
        transcript = canonical_transcript(value, duration_seconds=duration)
        expected_language = _expected_transcript_language(session.get("transcription_language"))
        raw_language = str(value.get("language") or "").strip().casefold() if isinstance(value, dict) else ""
        actual_language = {"hi": "hindi", "hindi": "hindi", "en": "english", "english": "english"}.get(raw_language)
        if actual_language != expected_language:
            raise ValueError("The committed transcript language does not match the selected session language.")
    except (ArtifactError, ArtifactValidationError, TranscriptValidationError,
            TypeError, ValueError, OverflowError, AttributeError) as exc:
        raise HTTPException(status_code=409, detail={
            "code": "transcript_stale",
            "message": "The committed transcript is missing, changed, or invalid for the current contract.",
        }) from exc
    return transcript


def _transcript_text(transcript: dict[str, Any]) -> str:
    return "".join(
        f"[{segment['start_seconds']:.3f} - {segment['end_seconds']:.3f}] {segment['text']}\n"
        for segment in transcript.get("segments", [])
    )


def _transcription_provider_rows(*, probe: bool = False) -> list[dict[str, Any]]:
    providers = configured_groq_providers(
        model=settings.groq_transcription_model,
        base_url=settings.groq_api_base_url,
    )
    if probe:
        rows = check_providers(providers, timeout_seconds=15.0)
    else:
        rows = [
            {
                "id": provider.id,
                "label": provider.label,
                "model": provider.model,
                "envName": provider.env_name,
                "configured": True,
                "status": "not_checked",
                "message": "Run the provider check before starting a workflow.",
                "limits": {},
                "quotaSource": "not_checked",
                "streamingMode": "chunked_events",
            }
            for provider in providers
        ]
    return rows


def _provider_order(value: str, *, available: list[str]) -> list[str]:
    raw = str(value or "").strip()
    if not raw:
        return list(available)
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        parsed = [part.strip() for part in raw.split(",") if part.strip()]
    if not isinstance(parsed, list):
        raise HTTPException(status_code=422, detail={"code": "invalid_provider_order", "message": "Transcription provider order must be a JSON array."})
    selected = [str(item).strip() for item in parsed if str(item).strip()]
    unknown = [item for item in selected if item not in available and item != "local"]
    if unknown:
        raise HTTPException(status_code=422, detail={"code": "invalid_provider_order", "message": f"Unknown transcription provider: {unknown[0]}."})
    ordered = [item for item in selected if item in available]
    ordered.extend(item for item in available if item not in ordered)
    return ordered


def _session_response(session_id: str) -> dict[str, Any]:
    detail = store.session_detail(session_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    terminal_render = _requires_committed_images(detail.get("state"))
    detail["contract"] = _cached_session_contract(
        session_id,
        require_images=terminal_render,
        require_release=detail.get("state") == "completed",
        require_manifest=_requires_manifest_projection(detail.get("state")),
        session=detail,
    )
    return detail


def _relative_artifact_path(session_id: str, relative_name: str) -> Path:
    return artifacts.resolve_path(session_id, relative_name)


@app.get("/health")
@app.get("/api/health")
def health() -> dict[str, Any]:
    auth = _safe_auth_status()
    catalog = _health_model_catalog(auth)
    configured = _catalog_model(catalog, settings.openai_model)
    return {
        "ok": True,
        "service": "audio2video",
        "runtime": {
            "host": settings.host,
            "port": settings.port,
            "frontendOrigins": list(settings.frontend_origins),
        },
        "model": settings.openai_model,
        "modelAvailable": configured is not None,
        "reasoningEfforts": list(configured.get("reasoningEfforts") or []) if configured else list(reasoning_efforts_for_model(settings.openai_model)),
        "openai": auth,
        "modelCatalogStatus": catalog.get("status"),
        "imageGeneration": _image_capability(catalog, auth),
        "transcription": {
            "model": settings.groq_transcription_model,
            "providers": _transcription_provider_rows(),
            "fallback": None,
        },
    }


@app.get("/live")
def live() -> dict[str, Any]:
    """Fast process liveness for the local watchdog; no provider/auth checks."""
    return {"ok": True, "service": "audio2video"}


@app.get("/api/settings")
@app.get("/api/config")
def get_settings_endpoint() -> dict[str, Any]:
    auth = _safe_auth_status()
    catalog = _cached_model_catalog()
    configured = _catalog_model(catalog, settings.openai_model)
    return {
        "product": "Audio2Video",
        "runtime": {
            "host": settings.host,
            "port": settings.port,
            "frontendOrigins": list(settings.frontend_origins),
        },
        "model": settings.openai_model,
        "modelAvailable": configured is not None,
        "reasoningEfforts": list(configured.get("reasoningEfforts") or []) if configured else list(reasoning_efforts_for_model(settings.openai_model)),
        "defaultReasoningEffort": settings.openai_reasoning_effort,
        "auth": auth,
        "modelCatalog": {
            "status": catalog.get("status"),
            "message": catalog.get("message"),
            "models": catalog.get("models") or [],
        },
        "imageGeneration": _image_capability(catalog, auth),
        "transcription": {
            "model": settings.groq_transcription_model,
            "languages": [
                {"id": "hindi", "label": "Hindi", "providerLanguage": "hi"},
                {"id": "english", "label": "English", "providerLanguage": "en"},
            ],
            "providers": _transcription_provider_rows(),
        },
        "limits": {
            "maxAudioBytes": settings.max_audio_bytes,
            "maxAudioDurationSeconds": settings.max_audio_duration_seconds,
            "maxPromptChars": settings.max_prompt_chars,
            "imageWorkers": settings.image_workers,
        },
    }


@app.get("/api/models")
@app.get("/api/openai/models")
def get_models() -> dict[str, Any]:
    catalog = _cached_model_catalog()
    return {
        "status": catalog.get("status"),
        "message": catalog.get("message"),
        "defaultModel": settings.openai_model,
        "models": [
            {
                **item,
                "capabilities": {
                    key: value for key, value in item.items()
                    if key not in {"id", "model", "displayName", "hidden"}
                },
            }
            for item in (catalog.get("models") or [])
            if isinstance(item, dict)
        ],
    }


@app.get("/api/onboarding")
def get_onboarding() -> dict[str, Any]:
    auth = _safe_auth_status()
    state = ensure_state(
        settings.state_dir / "onboarding.json",
        first_run=is_first_run_workspace(settings.project_root, settings.output_dir),
    )
    return {
        "required": state.get("required") is True and state.get("completed") is not True,
        "completed": state.get("completed") is True,
        "authFileExists": settings.openai_auth_file.is_file(),
        "authenticated": bool(auth.get("authenticated")),
        "authStatus": auth.get("status"),
        "authMessage": auth.get("message"),
    }


def _onboarding_ffmpeg_check() -> tuple[bool, str]:
    binaries = (("ffmpeg", shutil.which("ffmpeg")), ("ffprobe", shutil.which("ffprobe")))
    missing = [name for name, executable in binaries if not executable]
    if missing:
        return False, f"Required video tool(s) not found: {', '.join(missing)}. Install the bundled tools or add them to PATH."
    for name, executable in binaries:
        try:
            result = subprocess.run(
                [str(executable), "-version"], capture_output=True, text=True,
                timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False, f"{name} is present but did not start successfully."
        if result.returncode != 0:
            return False, f"{name} is present but failed its version check."
    return True, "FFmpeg and ffprobe both start successfully."


@app.post("/api/onboarding/check")
def check_onboarding_connection() -> dict[str, Any]:
    auth_file_exists = settings.openai_auth_file.is_file()
    auth = auth_status(settings.openai_auth_file) if auth_file_exists else {"authenticated": False, "status": "missing_auth_file"}
    authenticated = bool(auth.get("authenticated"))
    catalog = _read_model_catalog(auth) if authenticated else {"status": "not_authenticated", "models": [], "imageGenerationAvailable": False}
    configured_model = _catalog_model(catalog, settings.openai_model)
    model_ready = configured_model is not None
    image_ready = bool(catalog.get("imageGenerationAvailable"))
    checks: list[dict[str, Any]] = [
        {
            "id": "account", "title": "ChatGPT account", "required": True,
            "passed": auth_file_exists and authenticated,
            "detail": "Account connected on this computer." if authenticated else (
                str(auth.get("message") or "Connect your ChatGPT account to continue.")
                if auth_file_exists else "No sign-in found. Use Connect account below; there is no API key to copy."
            ),
        },
        {
            "id": "planner", "title": "GPT-6 Luna planner", "required": True,
            "passed": model_ready,
            "detail": f"{settings.openai_model} is available." if model_ready else (
                str(catalog.get("message") or f"{settings.openai_model} is not available to this account.")
            ),
        },
        {
            "id": "images", "title": "Image generation", "required": True,
            "passed": image_ready,
            "detail": "The connected account exposes image generation." if image_ready else (
                "Image generation is not available from the current account connection."
            ),
        },
    ]

    providers = configured_groq_providers(
        model=settings.groq_transcription_model,
        base_url=settings.groq_api_base_url,
    )
    provider_results = check_providers(providers, timeout_seconds=8.0) if providers else []
    groq_ready = any(row.get("status") == "ready" for row in provider_results)
    if groq_ready:
        transcription_detail = "A configured Groq transcription connection passed its live check."
    elif providers:
        transcription_detail = "No configured Groq connection passed its live check."
    else:
        transcription_detail = "No Groq transcription key is configured in .env."
    checks.append({
        "id": "transcription", "title": "Transcription", "required": True,
        "passed": groq_ready, "detail": transcription_detail,
    })

    ffmpeg_ready, ffmpeg_detail = _onboarding_ffmpeg_check()
    checks.append({
        "id": "rendering", "title": "Video rendering tools", "required": True,
        "passed": ffmpeg_ready, "detail": ffmpeg_detail,
    })

    all_required_passed = all(row["passed"] for row in checks if row["required"])
    check_id = secrets.token_urlsafe(24)
    state_path = settings.state_dir / "onboarding.json"
    state = read_state(state_path)
    if state.get("required") is True and state.get("completed") is not True:
        state["lastCheck"] = {
            "id": check_id,
            "checkedAt": time.time(),
            "allRequiredPassed": all_required_passed,
            "authenticated": authenticated,
        }
        write_state(state_path, state)
    return {
        "status": "ready" if all_required_passed else "attention",
        "authFileExists": auth_file_exists,
        "authenticated": authenticated,
        "model": settings.openai_model,
        "modelReady": model_ready,
        "imageGenerationAvailable": image_ready,
        "allRequiredPassed": all_required_passed,
        "checkId": check_id,
        "checks": checks,
        "message": None if all_required_passed else "Complete the failed checks, then run all checks again.",
    }


@app.post("/api/onboarding/complete")
def complete_onboarding(check_id: str = Query(..., min_length=16, max_length=128)) -> dict[str, Any]:
    state_path = settings.state_dir / "onboarding.json"
    state = read_state(state_path)
    last_check = state.get("lastCheck") if isinstance(state.get("lastCheck"), dict) else {}
    fresh = time.time() - float(last_check.get("checkedAt") or 0) <= 600
    if (
        state.get("required") is not True
        or last_check.get("id") != check_id
        or last_check.get("allRequiredPassed") is not True
        or last_check.get("authenticated") is not True
        or not fresh
        or not settings.openai_auth_file.is_file()
        or not _safe_auth_status().get("authenticated")
    ):
        raise HTTPException(status_code=409, detail={
            "code": "onboarding_checks_incomplete",
            "message": "Run all setup checks again. Every required check must pass before setup can be completed.",
        })
    state.update({"required": False, "completed": True, "completedAt": time.time()})
    state.pop("lastCheck", None)
    write_state(state_path, state)
    return {"required": False, "completed": True}


@app.get("/api/sessions")
def list_sessions(limit: int = 50) -> dict[str, Any]:
    sessions = store.list_sessions(limit)
    for session in sessions:
        requires_images = _requires_committed_images(session.get("state"))
        session["contract"] = _cached_session_contract(
            str(session["id"]),
            require_images=requires_images,
            require_release=str(session.get("state") or "") == "completed",
            require_manifest=_requires_manifest_projection(session.get("state")),
            session=session,
        )
    return {"sessions": sessions}


@app.get("/api/genres")
def get_genres() -> dict[str, Any]:
    try:
        modules = list_genre_modules(settings.project_root)
    except GenreModuleError as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "genre_modules_unavailable", "message": str(exc)},
        ) from exc
    return {
        "defaultGenre": "education",
        "genres": [module.public_dict() for module in modules],
        "transitions": [{key: item[key] for key in ("id", "label", "description")} for item in TRANSITIONS],
        "educationTransition": resolve_transition("education"),
    }


@app.get("/api/transcription/providers")
def get_transcription_providers() -> dict[str, Any]:
    return {
        "model": settings.groq_transcription_model,
        "providers": _transcription_provider_rows(),
        "fallback": None,
    }


@app.post("/api/transcription/providers/check")
def check_transcription_providers() -> dict[str, Any]:
    return {
        "model": settings.groq_transcription_model,
        "providers": _transcription_provider_rows(probe=True),
        "fallback": None,
        "checkedAt": time.time(),
    }


@app.post("/api/sessions")
async def create_session(
    audio: UploadFile = File(...),
    custom_prompt: str = Form(""),
    reasoning_effort: str = Form("low"),
    model: str = Form(""),
    transcription_language: str = Form("hindi"),
    transcription_provider_order: str = Form(""),
    genre: str = Form("education"),
    transition: str = Form(""),
    visual_review_required: bool = Form(False),
) -> JSONResponse:
    return await _create_session(
        audio=audio, custom_prompt=custom_prompt, reasoning_effort=reasoning_effort,
        model=model, transcription_language=transcription_language,
        transcription_provider_order=transcription_provider_order, genre=genre,
        transition=transition, visual_review_required=visual_review_required,
    )


async def _create_session(
    *, audio, custom_prompt="", reasoning_effort="low", model="",
    transcription_language="hindi", transcription_provider_order="",
    genre="education", transition="", visual_review_required=False,
    reserved_session_id=None, reserved_source_sha256=None,
) -> JSONResponse:
    try:
        selected_genre = load_genre_module(genre, settings.project_root)
    except GenreModuleError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_genre", "message": str(exc)},
        ) from exc
    try:
        selected_transition = resolve_transition(selected_genre.id, transition)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_transition", "message": str(exc)}) from exc
    selected_model = str(model or settings.openai_model).strip()
    effort = str(reasoning_effort or settings.openai_reasoning_effort).strip().lower()
    catalog = _cached_model_catalog()
    selected_record = _catalog_model(catalog, selected_model)
    if selected_record is None:
        status = str(catalog.get("status") or "model_unavailable")
        if status == "not_authenticated":
            status = "not_authenticated"
        raise HTTPException(
            status_code=409 if status != "ready" else 422,
            detail={
                "code": status,
                "message": str(catalog.get("message") or f"The selected OpenAI model is not entitled for this ChatGPT account: {selected_model}."),
            },
        )
    supported_efforts = tuple(
        str(value) for value in (selected_record.get("reasoningEfforts") or [])
    )
    if effort not in supported_efforts:
        raise HTTPException(status_code=422, detail={"code": "invalid_reasoning_effort", "message": f"Reasoning effort must be one of: {', '.join(supported_efforts)}."})
    prompt = str(custom_prompt or "").strip()
    if len(prompt) > settings.max_prompt_chars:
        raise HTTPException(status_code=422, detail={"code": "prompt_too_long", "message": f"Visual customization is limited to {settings.max_prompt_chars} characters."})
    language = str(transcription_language or "hindi").strip().casefold()
    if language not in {"hindi", "english"}:
        raise HTTPException(status_code=422, detail={"code": "invalid_transcription_language", "message": "Transcription language must be Hindi or English."})
    configured = configured_groq_providers(
        model=settings.groq_transcription_model,
        base_url=settings.groq_api_base_url,
    )
    configured_ids = [provider.id for provider in configured]
    selected_provider_order = _provider_order(transcription_provider_order, available=configured_ids)
    provider_checks = check_providers(configured, timeout_seconds=15.0)
    if len(provider_checks) != len(configured):
        raise HTTPException(status_code=503, detail={"code": "transcription_preflight_incomplete", "message": "The transcription provider preflight did not produce a result for every configured Groq credential. No session was started."})
    groq_ready = any(row.get("status") == "ready" for row in provider_checks)
    if not groq_ready:
        message = (
            "Every configured Groq credential failed its live check. Local Whisper is disabled."
            if configured else
            "No Groq credential is configured. Local Whisper is disabled."
        )
        raise HTTPException(status_code=409, detail={"code": "transcription_provider_unavailable", "message": message})
    provider = _safe_auth_status()
    if not provider.get("authenticated"):
        raise HTTPException(status_code=409, detail={"code": "not_authenticated", "message": "Connect ChatGPT before starting an Audio2Video session."})

    staging = artifacts.staging_dir()
    try:
        upload = await save_upload(audio, staging, max_bytes=settings.max_audio_bytes)
        if reserved_session_id and upload["sha256"] != reserved_source_sha256:
            raise ValueError("Queued audio changed during intake; no session was started.")
        probe = probe_audio(
            upload["path"], timeout_seconds=60.0,
            max_duration_seconds=settings.max_audio_duration_seconds,
        )
        session_id = reserved_session_id or store.allocate_session_id()
        prepare_session_directory(artifacts, session_id, reserved_source_sha256=reserved_source_sha256)
        artifacts.write_json(session_id, "render-options.json", {
            "version": 1, "genre": selected_genre.id, "transition": selected_transition,
        })
        relative_source = f"input{upload['suffix']}"
        source_artifact = artifacts.move_from_staging(upload["path"], session_id, relative_source)
        artifacts.write_json(session_id, "audio-probe.json", probe)
        session = store.create_session(
            session_id=session_id, source_filename=str(upload["filename"]),
            source_path=relative_source, source_sha256=str(source_artifact["sha256"]),
            custom_prompt=prompt, model=selected_model,
            reasoning_effort=effort,
            transcription_language=language,
            transcription_provider_order=selected_provider_order,
            genre=selected_genre.id,
            visual_review_required=visual_review_required,
        )
        artifacts.write_json(session_id, "manifest.json", {
            "version": 1,
            "session_id": session_id,
            "state": "queued",
            "source": {
                "filename": session["source_filename"],
                "path": session["source_path"],
                "sha256": session["source_sha256"],
            },
            "source_identity": get_source_identity(),
            "audio_probe": probe,
            "model": session["model"],
            "reasoning_effort": session["reasoning_effort"],
            "genre": session["genre"],
            "visual_review_required": session["visual_review_required"],
            "render_options": {"transition": selected_transition},
            "genre_module": module_metadata(selected_genre),
            "contract": {
                "planner_contract_version": PLANNER_CONTRACT_VERSION,
                "stage1_outline": "outline.json",
                "stage1_outline_markdown": "outline.md",
                "claim_extraction": "claim-extraction.json",
                "stage2_plan": "plan.md",
                "stage2_plan_format": PLAN_ARTIFACT_FORMAT,
                "stage2_image_map": "images.json",
                "stage3_visual_review": "required_before_compile" if visual_review_required else "not_requested",
            },
            "transcription": {
                "language": language,
                "providerOrder": selected_provider_order,
                "timingGranularity": "segment",
                "providerModel": settings.groq_transcription_model,
                "streamingMode": "chunked_events",
            },
            "providerPreflight": {
                "checkedAt": time.time(),
                "model": settings.groq_transcription_model,
                "providers": provider_checks,
                "localEnabled": False,
            },
            "artifacts": {},
        })
        events.emit(session_id, stage="pipeline", kind="created", source_filename=session["source_filename"], duration_seconds=probe["duration_seconds"])
        supervisor.enqueue(session_id)
        return JSONResponse(status_code=202, content={
            "session_id": session_id,
            "status": "queued",
            "events_url": f"/api/sessions/{session_id}/events",
        })
    except (AudioIngestError, ArtifactError, StoreError, OSError, ValueError) as exc:
        code = getattr(exc, "code", "session_create_failed")
        raise HTTPException(status_code=422, detail={"code": code, "message": str(exc)[:500]}) from exc
    finally:
        try:
            artifacts.cleanup_staging(staging)
        except (ArtifactError, OSError) as exc:
            # The upload was either committed or the request failed; the
            # staging directory is not allowed to become application state.
            LOGGER.warning("audio2video_staging_cleanup_failed error_type=%s", type(exc).__name__)


async def _youtube_intake(*, audio, reserved_session_id, reserved_source_sha256, slug, version, language, **options):
    order = options.pop("transcription_provider_order")
    return await _create_session(
        audio=audio, reserved_session_id=reserved_session_id,
        reserved_source_sha256=reserved_source_sha256,
        transcription_language=language, transcription_provider_order=json.dumps(order),
        **options,
    )


youtube = YoutubeQueue(settings=settings, store=store, artifacts=artifacts,
                       supervisor=supervisor, intake=_youtube_intake)
app.state.youtube = youtube


@app.get("/api/youtube")
def youtube_status() -> dict[str, Any]:
    channels, errors = youtube.channels()
    return {"root": str(youtube.root), "channels": channels, "jobs": youtube.jobs(),
            "errors": errors, "timezone": "Asia/Calcutta"}


@app.post("/api/youtube/channels")
async def save_youtube_channel(request: Request) -> dict[str, Any]:
    try:
        return youtube.save_channel(await request.json())
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_channel", "message": str(exc)}) from exc


@app.post("/api/youtube/run", status_code=202)
async def run_youtube_channels(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {"date", "channel"}:
            raise ValueError("Run accepts only date and channel filters.")
        return youtube.scan(run_date=body.get("date"), channel=body.get("channel"))
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_channel_run", "message": str(exc)}) from exc


@app.post("/api/youtube/jobs/{session_id}/retry", status_code=202)
def retry_youtube_job(session_id: str) -> dict[str, Any]:
    try:
        return youtube.retry(session_id)
    except (ValueError, StoreError) as exc:
        raise HTTPException(status_code=409, detail={"code": "channel_retry_rejected", "message": str(exc)}) from exc


@app.get("/api/youtube/jobs/{session_id}/{kind}")
def youtube_job_file(session_id: str, kind: str) -> FileResponse:
    job = next((item for item in youtube.jobs() if item["session_id"] == session_id), None)
    if not job or kind not in {"log", "video"}:
        raise HTTPException(status_code=404, detail="Channel job file was not found.")
    path = Path(job["log_path"] if kind == "log" else job["video_path"])
    if not path.is_file() or (kind == "video" and job["status"] != "completed"):
        raise HTTPException(status_code=404, detail="This job file is not yet available.")
    return FileResponse(path, media_type="video/mp4" if kind == "video" else "application/x-ndjson", filename=path.name)


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    return _session_response(session_id)


def _read_json_artifact(session_id: str, relative_name: str) -> dict[str, Any]:
    if store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    try:
        value = artifacts.read_json(session_id, relative_name)
    except (ArtifactError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Artifact is not available yet.") from exc
    if not isinstance(value, dict):
        raise HTTPException(status_code=422, detail="The committed artifact is not a JSON object.")
    return value


@app.get("/api/sessions/{session_id}/transcript")
def get_transcript(session_id: str) -> dict[str, Any]:
    if store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    session = store.get_session(session_id) or {}
    contract = _cached_session_contract(
        session_id,
        require_manifest=_requires_manifest_projection(session.get("state")),
        session=session,
    )
    if not contract.get("is_current"):
        raise HTTPException(status_code=409, detail={
            "code": "legacy_contract" if contract.get("status") == LEGACY_CONTRACT_STATUS else "artifact_not_ready",
            "message": contract["message"],
            "contract": contract,
        })
    return _read_committed_transcript(session_id, session)


@app.get("/api/sessions/{session_id}/plan")
def get_plan(session_id: str) -> dict[str, Any]:
    if store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    session = store.get_session(session_id) or {}
    contract = _cached_session_contract(
        session_id,
        require_images=_requires_committed_images(session.get("state")),
        require_release=str(session.get("state") or "") == "completed",
        require_manifest=_requires_manifest_projection(session.get("state")),
        session=session,
    )
    if not contract.get("is_current"):
        raise HTTPException(status_code=409, detail={
            "code": "legacy_contract" if contract.get("status") == LEGACY_CONTRACT_STATUS else "artifact_not_ready",
            "message": contract["message"],
            "contract": contract,
        })
    row = store.get_plan(session_id)
    if row is None or row.get("status") != "complete":
        raise HTTPException(status_code=404, detail="The validated plan is not available yet.")
    return {
        "plan": row.get("plan") or {},
        "artifact_path": row.get("artifact_path"),
        "artifact_sha256": row.get("artifact_sha256"),
        "image_map_path": row.get("image_map_path"),
        "image_map_sha256": row.get("image_map_sha256"),
        "contract": contract,
    }


@app.get("/api/sessions/{session_id}/images")
def get_images(session_id: str) -> dict[str, Any]:
    session = store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    contract = _cached_session_contract(
        session_id,
        require_images=True,
        require_manifest=_requires_manifest_projection(session.get("state")),
        session=session,
    )
    if contract.get("status") != "current":
        raise HTTPException(status_code=409, detail={
            "code": "legacy_contract" if contract.get("status") == LEGACY_CONTRACT_STATUS else "image_map_not_ready",
            "message": contract["message"],
            "contract": contract,
        })
    value = _read_json_artifact(session_id, "images.json")
    transcription = store.get_transcription(session_id) or {}
    duration = transcription.get("duration_seconds")
    if duration is None:
        try:
            duration = artifacts.read_json(session_id, "audio-probe.json").get("duration_seconds")
        except (ArtifactError, AttributeError, TypeError, ValueError):
            duration = None
    if duration is None:
        raise HTTPException(status_code=409, detail={
            "code": "image_map_not_ready",
            "message": "The image map cannot be served until the committed audio duration is available.",
        })
    try:
        validate_image_map(
            value,
            session_id=session_id,
            duration_seconds=float(duration),
            enforce_pacing=True,
        )
    except (ImageMapValidationError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail={
            "code": "image_map_stale_or_invalid",
            "message": "The committed image map failed the current render contract and must be regenerated.",
        }) from exc
    return value


@app.post("/api/sessions/{session_id}/cancel")
def cancel_session(session_id: str) -> dict[str, Any]:
    try:
        supervisor.cancel(session_id)
    except StoreError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc
    return _session_response(session_id)


@app.post("/api/sessions/{session_id}/retry")
def retry_session(session_id: str) -> dict[str, Any]:
    try:
        supervisor.retry(session_id)
    except StoreConflictError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except StoreError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc
    return _session_response(session_id)


@app.post("/api/sessions/{session_id}/visual-review")
async def submit_visual_review(session_id: str, request: Request) -> dict[str, Any]:
    """Record the mandatory human Stage 3 review before compilation."""

    session = store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    if session.get("state") != "reviewing_images":
        raise HTTPException(status_code=409, detail={
            "code": "visual_review_not_pending",
            "message": "The session is not waiting at the Stage 3 visual-review boundary.",
        })
    contract = _cached_session_contract(
        session_id,
        require_images=True,
        session=session,
    )
    if not contract.get("is_current"):
        raise HTTPException(status_code=409, detail={
            "code": "image_set_not_current",
            "message": "The image set changed or failed current-contract validation; it cannot be reviewed as release input.",
            "contract": contract,
        })
    try:
        body = await request.json()
    except (TypeError, ValueError):
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail={"code": "invalid_visual_review", "message": "Visual review requires a JSON object."})
    try:
        score = float(body.get("score"))
    except (TypeError, ValueError, OverflowError):
        score = -1.0
    reviewer = str(body.get("reviewer") or "").strip()
    notes = str(body.get("notes") or "").strip()
    attestation = str(body.get("attestation") or "").strip()
    raw_checks = body.get("checks")
    checks_valid = (
        isinstance(raw_checks, dict)
        and set(raw_checks) == set(VISUAL_REVIEW_CHECK_KEYS)
        and all(type(value) is bool for value in raw_checks.values())
    )
    checks = dict(raw_checks) if checks_valid else {}
    if not math.isfinite(score) or not 0 <= score <= 100 or not reviewer or not notes or len(reviewer) > 120 or len(notes) > 2000 or not checks_valid:
        raise HTTPException(status_code=422, detail={
            "code": "invalid_visual_review",
            "message": "Provide a reviewer, notes, a numeric score from 0 to 100, and every global visual-review checklist item; frame evidence is also required.",
        })
    plan = store.get_plan(session_id) or {}
    image_map_hash = str(plan.get("image_map_sha256") or "")
    if not image_map_hash:
        raise HTTPException(status_code=409, detail={
            "code": "image_map_not_committed",
            "message": "The current image-map hash is unavailable; review cannot be recorded.",
        })
    image_set_hash = str(contract.get("image_set_sha256") or "")
    if not image_set_hash:
        raise HTTPException(status_code=409, detail={
            "code": "image_set_not_committed",
            "message": "The current image-byte fingerprint is unavailable; review cannot be recorded.",
        })
    try:
        frame_evidence = validate_frame_evidence(
            body.get("frame_evidence"), store.list_images(session_id),
            require_all_true=score > 80,
        )
        attestation = validate_review_attestation(attestation)
    except VisualReviewValidationError as exc:
        raise HTTPException(status_code=422, detail={
            "code": "invalid_visual_review_evidence",
            "message": str(exc),
        }) from exc
    if score > 80:
        try:
            store.upsert_visual_review(
                session_id, image_map_sha256=image_map_hash, status="passed",
                image_set_sha256=image_set_hash,
                score=score, reviewer=reviewer, notes=notes, checks=checks,
                frame_evidence=frame_evidence, attestation=attestation,
            )
        except StoreError as exc:
            raise HTTPException(status_code=409, detail={"code": getattr(exc, "code", "visual_review_conflict"), "message": str(exc)}) from exc
        try:
            store.queue_after_visual_review(
                session_id, image_map_sha256=image_map_hash,
                image_set_sha256=image_set_hash,
            )
        except StoreConflictError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
        events.emit(
            session_id, stage="reviewing_images", kind="visual_review_passed",
            image_map_sha256=image_map_hash, image_set_sha256=image_set_hash,
            score=score, reviewer=reviewer, checks=checks,
            frame_count=len(frame_evidence),
        )
        supervisor.refresh_manifest(session_id)
        supervisor.enqueue(session_id)
        return _session_response(session_id)

    review_status = "needs_revision" if score >= 50 else "rejected"
    try:
        store.upsert_visual_review(
            session_id, image_map_sha256=image_map_hash, status=review_status,
            image_set_sha256=image_set_hash,
            score=score, reviewer=reviewer, notes=notes, checks=checks,
            frame_evidence=frame_evidence, attestation=attestation,
        )
    except StoreError as exc:
        raise HTTPException(status_code=409, detail={"code": getattr(exc, "code", "visual_review_conflict"), "message": str(exc)}) from exc
    error_code = "visual_review_needs_revision" if score >= 50 else "visual_review_rejected"
    message = (
        "Stage 3 review scored 50–80; revise the image contract or prompts and retry before compilation."
        if score >= 50 else
        "Stage 3 review scored below 50; compilation is blocked and this run requires a new attempt."
    )
    state = "partial" if score >= 50 else "failed"
    store.set_error(session_id, code=error_code, message=message, state=state)
    events.emit(
        session_id, stage="reviewing_images", kind="visual_review_failed",
        image_map_sha256=image_map_hash, image_set_sha256=image_set_hash,
        score=score, reviewer=reviewer,
        checks=checks,
        frame_count=len(frame_evidence),
        review_status=review_status,
    )
    supervisor.refresh_manifest(session_id)
    return _session_response(session_id)


@app.get("/api/sessions/{session_id}/events")
async def session_events(session_id: str, request: Request, after_id: int = 0) -> StreamingResponse:
    if store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    header_cursor = 0
    try:
        header_cursor = max(0, int(request.headers.get("Last-Event-ID", "0") or 0))
    except (TypeError, ValueError, OverflowError):
        header_cursor = 0
    return StreamingResponse(
        sse_events(request, store, session_id, max(0, int(after_id), header_cursor)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/sessions/{session_id}/events/replay")
def replay_session_events(session_id: str, after_id: int = 0, limit: int = 500) -> dict[str, Any]:
    if store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    return {"events": store.events_after(session_id, max(0, int(after_id)), min(500, max(1, int(limit))))}


@app.get("/api/sessions/{session_id}/artifact/{relative_name:path}")
@app.get("/api/sessions/{session_id}/artifacts/{relative_name:path}")
def get_artifact(session_id: str, relative_name: str, legacy: bool = Query(False)) -> FileResponse:
    session = store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Audio2Video session was not found.")
    normalized_name = str(relative_name or "").replace("\\", "/").strip("/")
    known_static = {
        "audio-probe.json", "transcript.json", "transcript.live.json", "transcript.txt",
        "outline-preflight.json", "outline.json", "outline.md", "claim-extraction.json",
        "plan.md", "images.json", "analysis_context.json", "manifest.json", "video.mp4",
    }
    is_final_image = bool(re.fullmatch(r"images/[0-9]{3}\.png", normalized_name))
    is_preview_image = bool(re.fullmatch(r"images/\.preview-[0-9]{3}\.png", normalized_name))
    is_source = normalized_name == str(session.get("source_path") or "")
    if normalized_name not in known_static and not is_final_image and not is_preview_image and not is_source:
        raise HTTPException(status_code=404, detail="This artifact is not part of the public session contract.")

    require_images = is_final_image or normalized_name == "video.mp4"
    require_release = normalized_name == "video.mp4"
    contract = _cached_session_contract(
        session_id,
        require_images=require_images,
        require_release=require_release,
        require_manifest=_requires_manifest_projection(session.get("state")) or normalized_name == "manifest.json",
        session=session,
    )
    is_legacy = contract.get("status") == LEGACY_CONTRACT_STATUS
    if is_legacy and not legacy:
        raise HTTPException(status_code=409, detail={
            "code": "legacy_contract",
            "message": contract["message"],
            "contract": contract,
        })
    current_required = artifact_requires_current_contract(normalized_name) or is_final_image or is_preview_image
    if current_required and not contract.get("is_current") and not (legacy and is_legacy):
        raise HTTPException(status_code=409, detail={
            "code": "legacy_contract" if is_legacy else "artifact_not_ready",
            "message": contract["message"],
            "contract": contract,
        })
    # Downloading a verified local result is not publishing a deployment.
    # video_ready still requires the exact image set and selected review policy.
    if require_release and not contract.get("video_ready") and not (legacy and is_legacy):
        raise HTTPException(status_code=409, detail={
            "code": "video_not_release_ready",
            "message": "The video must finish compilation and satisfy this session's selected review policy before release.",
            "contract": contract,
        })
    if normalized_name == "images.json" and contract.get("is_current"):
        # Keep the download route behind the same contract gate as the JSON
        # endpoint. Otherwise a stale map can still be opened directly from a
        # durable-artifact link even though the API correctly rejects it.
        get_images(session_id)
    if normalized_name == "video.mp4" and contract.get("is_current"):
        compilation = store.get_compilation(session_id) or {}
        expected = str(compilation.get("sha256") or "")
        try:
            artifacts.verify(session_id, "video.mp4", expected)
        except (ArtifactError, ArtifactValidationError) as exc:
            raise HTTPException(status_code=409, detail={
                "code": "video_stale",
                "message": "The compiled video is missing or changed and must be regenerated.",
                "contract": contract,
            }) from exc
    if is_final_image and contract.get("is_current"):
        try:
            number = int(normalized_name.split("/")[1].split(".")[0])
            image = store.get_image(session_id, number)
            if not image or image.get("status") != "complete" or image.get("image_path") != normalized_name:
                raise ArtifactValidationError("The requested frame is not a current committed image.")
            artifacts.verify(session_id, normalized_name, str(image.get("sha256") or ""))
        except (ArtifactError, ArtifactValidationError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail={
                "code": "image_stale",
                "message": "The requested frame is not a current committed image.",
                "contract": contract,
            }) from exc
    if is_preview_image and contract.get("is_current"):
        try:
            number = int(normalized_name.split(".")[-2].split("-")[-1])
            image = store.get_image(session_id, number)
            if not image or image.get("preview_path") != normalized_name:
                raise ArtifactValidationError("The requested preview is not current.")
            artifacts.verify(session_id, normalized_name, str(image.get("preview_sha256") or ""))
        except (ArtifactError, ArtifactValidationError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail={
                "code": "preview_stale",
                "message": "The requested preview is not a current committed image preview.",
                "contract": contract,
            }) from exc
    if is_source:
        try:
            artifacts.verify(session_id, normalized_name, str(session.get("source_sha256") or ""))
        except (ArtifactError, ArtifactValidationError) as exc:
            raise HTTPException(status_code=409, detail={
                "code": "source_stale",
                "message": "The retained source audio is missing or changed.",
            }) from exc
    if normalized_name == "transcript.json" and not (legacy and is_legacy):
        transcription = store.get_transcription(session_id) or {}
        expected = str(transcription.get("artifact_sha256") or "")
        if expected:
            try:
                artifacts.verify(session_id, str(transcription.get("artifact_path") or normalized_name), expected)
            except (ArtifactError, ArtifactValidationError) as exc:
                raise HTTPException(status_code=409, detail={
                    "code": "transcript_stale",
                    "message": "The committed transcript is missing or changed.",
                }) from exc
    try:
        path = _relative_artifact_path(session_id, relative_name)
    except (ArtifactPathError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Artifact is not available yet.")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    headers = {"X-Audio2Video-Contract": str(contract.get("status") or "unknown")}
    if is_legacy:
        headers["X-Audio2Video-Notice"] = "Legacy contract; regenerate"
    return FileResponse(path, media_type=media_type, filename=path.name, headers=headers)


@app.post("/api/auth/login/start")
@app.post("/api/openai/login/start")
def start_login() -> dict[str, Any]:
    try:
        result = auth_controller.start_login()
        _invalidate_model_catalog()
        return result
    except OpenAIIntegrationError as exc:
        raise HTTPException(status_code=502, detail={"code": exc.code, "message": str(exc)}) from exc


@app.get("/api/auth/login/{login_id}")
def poll_login(login_id: str) -> dict[str, Any]:
    try:
        result = auth_controller.poll_login(login_id)
        if result.get("authenticated"):
            _invalidate_model_catalog()
        return result
    except OpenAIIntegrationError as exc:
        raise HTTPException(status_code=502, detail={"code": exc.code, "message": str(exc)}) from exc


@app.post("/api/openai/login/poll")
async def poll_openai_login(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except (TypeError, ValueError):
        body = {}
    login_id = body.get("login_id") if isinstance(body, dict) else None
    if not login_id and isinstance(body, dict):
        login_id = body.get("loginId")
    if not str(login_id or "").strip():
        raise HTTPException(status_code=422, detail={"code": "login_id_required", "message": "A login transaction identifier is required."})
    return poll_login(str(login_id))


@app.post("/api/auth/login/cancel")
def cancel_login(login_id: str | None = None) -> dict[str, Any]:
    try:
        return auth_controller.cancel_login(login_id)
    except OpenAIIntegrationError as exc:
        raise HTTPException(status_code=502, detail={"code": exc.code, "message": str(exc)}) from exc


@app.post("/api/auth/logout")
@app.post("/api/openai/logout")
def logout() -> dict[str, Any]:
    try:
        result = auth_controller.logout()
        _invalidate_model_catalog()
        return result
    except OpenAIIntegrationError as exc:
        raise HTTPException(status_code=502, detail={"code": exc.code, "message": str(exc)}) from exc


@app.get("/api/openai/status")
def openai_status() -> dict[str, Any]:
    return _safe_auth_status()


@app.get("/api/openai/rate-limits")
def openai_rate_limits() -> dict[str, Any]:
    """Return safe subscription quota metadata for the local settings page."""
    auth = _safe_auth_status()
    if not auth.get("authenticated"):
        return {
            "status": "not_authenticated",
            "message": "Connect ChatGPT before reading subscription usage.",
            "rateLimits": None,
        }
    try:
        result = rate_limits(
            auth_path=settings.openai_auth_file,
            codex_command=settings.codex_command,
        )
    except OpenAIIntegrationError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    return {
        "status": "ready",
        "message": "Usage is read from the connected ChatGPT subscription.",
        "rateLimits": result.get("rateLimits") if isinstance(result, dict) else {},
    }


@app.exception_handler(StoreError)
async def store_error_handler(_request: Request, exc: StoreError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": {"code": exc.code, "message": str(exc)[:500]}})
