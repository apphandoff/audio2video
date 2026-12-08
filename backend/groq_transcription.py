"""Groq Speech-to-Text provider discovery, health checks, and requests.

Groq's transcription endpoint returns a completed JSON response rather than
token deltas.  The pipeline therefore submits bounded audio chunks and emits
each timestamped response as soon as that chunk is complete.  This gives the
UI durable, ordered progress while keeping provider failures resumable at the
last committed chunk boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import mimetypes
import os
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import quote

import httpx


DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "whisper-large-v3-turbo"
GROQ_MAX_PROMPT_CHARS = 900
GROQ_AUDIO_STREAMING_MODE = "chunked_events"

# Groq's Whisper free-tier budget is 20 requests/minute at organization
# scope, not a fresh budget for each API key. Do not burst short clips into
# that limit. Deployments with a confirmed higher quota can configure it.
# https://console.groq.com/docs/rate-limits
_request_budget_lock = threading.Lock()
_next_transcription_request: dict[str, float] = {}


def _reserve_transcription_slot(provider: "GroqProvider", cancel_event: Any = None) -> None:
    rpm = float(os.environ.get("GROQ_TRANSCRIPTION_REQUESTS_PER_MINUTE", "20"))
    if not 0 < rpm <= 400:
        raise ValueError("GROQ_TRANSCRIPTION_REQUESTS_PER_MINUTE must be between 0 and 400.")
    scope = provider.base_url + ":" + provider.model
    with _request_budget_lock:
        now = time.monotonic()
        ready = max(now, _next_transcription_request.get(scope, now))
        _next_transcription_request[scope] = ready + 60.0 / rpm
    delay = max(0.0, ready - now)
    if cancel_event is not None:
        if cancel_event.wait(delay):
            raise GroqProviderError("Transcription was cancelled.", code="cancelled", provider_id=provider.id)
    elif delay:
        time.sleep(delay)


class GroqProviderError(RuntimeError):
    """A safe, classified failure from one Groq credential."""

    def __init__(self, message: str, *, code: str = "provider_error",
                 provider_id: str = "", status_code: int | None = None,
                 limits: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.provider_id = provider_id
        self.status_code = status_code
        self.limits = limits or {}


@dataclass(frozen=True)
class GroqProvider:
    id: str
    label: str
    env_name: str
    api_key: str
    model: str
    base_url: str = DEFAULT_GROQ_BASE_URL


def _model_name(value: str | None) -> str:
    return str(value or "").strip() or DEFAULT_GROQ_MODEL


def _split_keys(value: str) -> list[str]:
    return [item.strip() for item in value.replace("\r", "\n").replace(",", "\n").replace(";", "\n").split("\n") if item.strip()]


def configured_groq_providers(*, model: str | None = None,
                              base_url: str | None = None) -> list[GroqProvider]:
    """Discover numbered Groq keys without ever returning them to callers."""
    entries: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    explicit = os.environ.get("GROQ_API_KEYS", "")
    if explicit:
        for index, key in enumerate(_split_keys(explicit), start=1):
            if key not in seen:
                entries.append((index, f"GROQ_API_KEYS[{index}]", key))
                seen.add(key)

    names: list[tuple[int, str]] = []
    for name in os.environ:
        if name == "GROQ_API_KEY":
            names.append((0, name))
            continue
        if name.startswith("GROQ_API_KEY"):
            suffix = name[len("GROQ_API_KEY"):]
            if suffix.startswith("_"):
                suffix = suffix[1:]
            if suffix.isdigit():
                names.append((int(suffix), name))
    for order, name in sorted(names, key=lambda item: (item[0], item[1])):
        key = str(os.environ.get(name) or "").strip()
        if key and key not in seen:
            entries.append((order, name, key))
            seen.add(key)

    chosen_model = _model_name(model or os.environ.get("GROQ_TRANSCRIPTION_MODEL") or os.environ.get("GROQ_MODEL"))
    chosen_base = str(base_url or os.environ.get("GROQ_API_BASE_URL") or DEFAULT_GROQ_BASE_URL).strip().rstrip("/")
    providers: list[GroqProvider] = []
    for index, (order, env_name, key) in enumerate(entries, start=1):
        # A stable UI id is independent of whether the user used KEY1 or
        # KEY_1, and the order follows the numbered env convention.
        provider_number = order if order > 0 else index
        provider_id = f"groq-{provider_number}"
        if any(item.id == provider_id for item in providers):
            provider_id = f"groq-{index}"
        providers.append(GroqProvider(
            id=provider_id,
            label=f"Groq {index}",
            env_name=env_name,
            api_key=key,
            model=chosen_model,
            base_url=chosen_base,
        ))
    return providers


def language_request(language: str | None) -> tuple[str, str]:
    """Return the explicit Whisper language code and a bounded guidance prompt."""
    value = str(language or "hindi").strip().casefold()
    if value in {"english", "en"}:
        return "en", ""
    if value in {"hindi", "hi"}:
        return "hi", ""
    raise ValueError("Transcription language must be Hindi or English; Hinglish is not supported.")


def _limits(headers: httpx.Headers) -> dict[str, Any]:
    """Expose Groq's documented quota headers without exposing credentials."""
    mapping = {
        "limitRequests": "x-ratelimit-limit-requests",
        "remainingRequests": "x-ratelimit-remaining-requests",
        "resetRequests": "x-ratelimit-reset-requests",
        "limitTokens": "x-ratelimit-limit-tokens",
        "remainingTokens": "x-ratelimit-remaining-tokens",
        "resetTokens": "x-ratelimit-reset-tokens",
        "retryAfter": "retry-after",
        # Groq documents the request/token headers publicly. Some accounts
        # also return these audio-window headers on inference responses; keep
        # them when present without claiming that every account exposes them.
        "limitAudioSeconds": "x-ratelimit-limit-audio-seconds",
        "remainingAudioSeconds": "x-ratelimit-remaining-audio-seconds",
        "resetAudioSeconds": "x-ratelimit-reset-audio-seconds",
    }
    return {key: headers[name] for key, name in mapping.items() if headers.get(name) is not None}


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (ValueError, TypeError):
        body = {}
    error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else body
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "Groq rejected the request.")[:300]
    return f"Groq returned HTTP {response.status_code}."


def _raise_response(response: httpx.Response, provider: GroqProvider) -> None:
    status = int(response.status_code)
    limits = _limits(response.headers)
    if status == 401:
        raise GroqProviderError("The Groq credential was rejected.", code="auth_error", provider_id=provider.id, status_code=status, limits=limits)
    if status == 403:
        raise GroqProviderError("The Groq credential is not allowed to use this endpoint.", code="forbidden", provider_id=provider.id, status_code=status, limits=limits)
    if status == 404:
        raise GroqProviderError("The configured Groq transcription model or endpoint was not found.", code="model_unavailable", provider_id=provider.id, status_code=status, limits=limits)
    if status == 413:
        raise GroqProviderError("The audio chunk is larger than this Groq account permits.", code="file_too_large", provider_id=provider.id, status_code=status, limits=limits)
    if status == 429:
        raise GroqProviderError("Groq rate limit: " + _error_message(response), code="rate_limited", provider_id=provider.id, status_code=status, limits=limits)
    if status >= 500:
        raise GroqProviderError("Groq is temporarily unavailable.", code="provider_unavailable", provider_id=provider.id, status_code=status, limits=limits)
    raise GroqProviderError(_error_message(response), code="provider_error", provider_id=provider.id, status_code=status, limits=limits)


def _http_client(timeout_seconds: float) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(max(5.0, float(timeout_seconds)), connect=min(15.0, max(5.0, float(timeout_seconds)))),
        follow_redirects=False,
        headers={"User-Agent": "Audio2Video/GroqTranscription"},
    )


def check_provider(provider: GroqProvider, *, timeout_seconds: float = 15.0) -> dict[str, Any]:
    """Perform a real, low-cost exact-model probe against Groq.

    This deliberately uses the model-retrieve endpoint rather than sending a
    paid audio request. Groq's audio endpoint returns one completed JSON
    response per request, so the product's live stream is emitted at chunk
    boundaries by the transcription service.
    """
    started = time.monotonic()
    try:
        with _http_client(timeout_seconds) as client:
            response = client.get(
                f"{provider.base_url}/models/{quote(provider.model, safe='')}",
                headers={"Authorization": f"Bearer {provider.api_key}"},
            )
        limits = _limits(response.headers)
        if response.status_code >= 400:
            _raise_response(response, provider)
        try:
            body = response.json()
        except (ValueError, TypeError) as exc:
            raise GroqProviderError("Groq returned an invalid model catalog.", code="invalid_response", provider_id=provider.id, limits=limits) from exc
        model_id = str(body.get("id") or "") if isinstance(body, dict) else ""
        if model_id and model_id != provider.model:
            raise GroqProviderError(f"Groq model {provider.model} is not available for this credential.", code="model_unavailable", provider_id=provider.id, limits=limits)
        # Keep compatibility with a proxy that wraps the retrieve response in
        # a list, but never treat an empty/non-object body as a successful
        # model probe.
        if not model_id:
            model_ids = {str(item.get("id") or "") for item in (body.get("data") or []) if isinstance(item, dict)} if isinstance(body, dict) else set()
            if provider.model not in model_ids:
                raise GroqProviderError(f"Groq model {provider.model} is not available for this credential.", code="model_unavailable", provider_id=provider.id, limits=limits)
        return {
            "id": provider.id, "label": provider.label, "model": provider.model,
            "envName": provider.env_name, "configured": True, "status": "ready",
            "message": "Credential and transcription model are available.",
            "latencyMs": round((time.monotonic() - started) * 1000), "limits": limits,
            "quotaSource": "response_headers" if limits else "not_returned_by_probe",
            "streamingMode": GROQ_AUDIO_STREAMING_MODE,
        }
    except GroqProviderError as exc:
        return {
            "id": provider.id, "label": provider.label, "model": provider.model,
            "envName": provider.env_name, "configured": True, "status": exc.code,
            "message": str(exc), "latencyMs": round((time.monotonic() - started) * 1000),
            "limits": exc.limits,
            "quotaSource": "response_headers" if exc.limits else "not_returned_by_probe",
            "streamingMode": GROQ_AUDIO_STREAMING_MODE,
        }
    except httpx.TimeoutException as exc:
        return {
            "id": provider.id, "label": provider.label, "model": provider.model,
            "envName": provider.env_name, "configured": True, "status": "timeout",
            "message": "Groq did not answer within the provider check timeout.",
            "latencyMs": round((time.monotonic() - started) * 1000), "limits": {},
            "quotaSource": "not_returned_by_probe", "streamingMode": GROQ_AUDIO_STREAMING_MODE,
        }
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return {
            "id": provider.id, "label": provider.label, "model": provider.model,
            "envName": provider.env_name, "configured": True, "status": "network_error",
            "message": f"Could not reach Groq ({type(exc).__name__}).",
            "latencyMs": round((time.monotonic() - started) * 1000), "limits": {},
            "quotaSource": "not_returned_by_probe", "streamingMode": GROQ_AUDIO_STREAMING_MODE,
        }


def check_providers(providers: list[GroqProvider], *, timeout_seconds: float = 15.0) -> list[dict[str, Any]]:
    return [check_provider(provider, timeout_seconds=timeout_seconds) for provider in providers]


def transcribe_file(provider: GroqProvider, audio_path: str | Path, *, language: str,
                    prompt: str, timeout_seconds: float = 600.0,
                    cancel_event: Any = None) -> dict[str, Any]:
    """Call Groq's OpenAI-compatible multipart transcription endpoint."""
    if cancel_event is not None and cancel_event.is_set():
        raise GroqProviderError("Transcription was cancelled.", code="cancelled", provider_id=provider.id)
    path = Path(audio_path).resolve()
    if not path.is_file():
        raise GroqProviderError("The audio chunk is missing.", code="file_missing", provider_id=provider.id)
    _reserve_transcription_slot(provider, cancel_event)
    language_code, _ = language_request(language)
    prompt_text = str(prompt or "").strip()[:GROQ_MAX_PROMPT_CHARS]
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    try:
        with path.open("rb") as handle, _http_client(timeout_seconds) as client:
            multipart_fields = [
                ("model", (None, provider.model)),
                ("language", (None, language_code)),
                ("response_format", (None, "verbose_json")),
                ("timestamp_granularities[]", (None, "segment")),
                ("temperature", (None, "0")),
            ]
            if prompt_text:
                multipart_fields.append(("prompt", (None, prompt_text)))
            multipart_fields.append(("file", (path.name, handle, mime)))
            response = client.post(
                f"{provider.base_url}/audio/transcriptions",
                headers={"Authorization": f"Bearer {provider.api_key}"},
                files=multipart_fields,
            )
        if response.status_code >= 400:
            _raise_response(response, provider)
        try:
            payload = response.json()
        except (ValueError, TypeError) as exc:
            raise GroqProviderError("Groq returned an invalid transcription response.", code="invalid_response", provider_id=provider.id) from exc
        if not isinstance(payload, dict):
            raise GroqProviderError("Groq returned an invalid transcription response.", code="invalid_response", provider_id=provider.id)
        raw_segments = payload.get("segments")
        segments = [dict(item) for item in raw_segments if isinstance(item, dict)] if isinstance(raw_segments, list) else []
        # Segment timing is the provider contract. Unrequested word timings
        # must never replace it, even if a proxy includes them in the response.
        for segment in segments:
            segment["timing_granularity"] = "segment"
            segment["words"] = []
        return {
            "text": str(payload.get("text") or ""),
            "language": language_code,
            "segments": segments,
            "timing_granularity": "segment",
            "provider_response": payload,
            "provider_id": provider.id,
            "provider_model": provider.model,
            "request_id": str((payload.get("x_groq") or {}).get("id") or response.headers.get("x-request-id") or "") or None,
            "limits": _limits(response.headers),
            "streaming_mode": GROQ_AUDIO_STREAMING_MODE,
        }
    except httpx.TimeoutException as exc:
        raise GroqProviderError("Groq transcription timed out.", code="timeout", provider_id=provider.id) from exc
    except GroqProviderError:
        raise
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise GroqProviderError(f"Groq transcription request failed ({type(exc).__name__}).", code="network_error", provider_id=provider.id) from exc
