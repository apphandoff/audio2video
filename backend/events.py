"""Durable lifecycle events and SSE replay helpers."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from .audio_store import AudioStore, TERMINAL_STATES
from .artifact_store import ArtifactStore


LOGGER = logging.getLogger(__name__)
SECRET_KEYS = {"authorization", "access_token", "refresh_token", "token", "cookie", "password", "secret", "body", "response"}
PRIVATE_KEYS = {"prompt", "custom_prompt", "transcript", "image_bytes", "raw_text", "raw_response"}


def safe_event_payload(value: Any, *, key: str = "") -> Any:
    lowered = key.casefold()
    if lowered in SECRET_KEYS or any(part in lowered for part in ("token", "password", "cookie", "authorization")):
        return "[redacted]"
    if lowered in PRIVATE_KEYS or any(part in lowered for part in ("prompt", "transcript", "response_body")):
        return "[redacted]"
    if isinstance(value, dict):
        return {str(name): safe_event_payload(item, key=str(name)) for name, item in value.items()}
    if isinstance(value, list):
        return [safe_event_payload(item, key=key) for item in value[:100]]
    if isinstance(value, tuple):
        return [safe_event_payload(item, key=key) for item in value[:100]]
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


class EventRecorder:
    """SQLite is authoritative; events.jsonl is a durable human-inspection projection."""

    def __init__(self, store: AudioStore, artifacts: ArtifactStore):
        self.store = store
        self.artifacts = artifacts

    def emit(self, session_id: str, *, stage: str, kind: str, **payload: Any) -> dict[str, Any]:
        safe = safe_event_payload(payload)
        event = self.store.append_event(session_id, stage=stage, kind=kind, payload=safe)
        try:
            self.artifacts.append_jsonl(session_id, "events.jsonl", {
                "id": event["id"], "stage": stage, "kind": kind,
                **safe, "created_at": event["created_at"],
            })
        except (OSError, RuntimeError) as exc:
            # The database remains the source of truth and SSE can still replay.
            # Startup repair rewrites the projection from SQLite when needed.
            LOGGER.warning("event_projection_failed session=%s error_type=%s", session_id, type(exc).__name__)
        return event

    def repair_projection(self, session_id: str) -> None:
        """Rebuild a missing/stale JSONL projection from the durable event table."""
        events = self.store.events_after(session_id, 0, 100000)
        encoded = "".join(
            json.dumps({"id": event["id"], "stage": event["stage"], "kind": event["kind"], **safe_event_payload(event.get("payload") or {}), "created_at": event["created_at"]}, ensure_ascii=False, separators=(",", ":")) + "\n"
            for event in events
        )
        self.artifacts.write_text(session_id, "events.jsonl", encoded)


async def sse_events(request: Any, store: AudioStore, session_id: str, after_id: int) -> AsyncIterator[str]:
    """Replay durable events then wait for new rows without inventing progress."""
    cursor = max(0, int(after_id))
    last_heartbeat = time.monotonic()
    while True:
        if await request.is_disconnected():
            return
        events = store.events_after(session_id, cursor, 100)
        if events:
            for event in events:
                cursor = int(event["id"])
                payload = {"id": cursor, "stage": event["stage"], "kind": event["kind"], **(event.get("payload") or {}), "created_at": event["created_at"]}
                yield f"id: {cursor}\nevent: {event['kind']}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"
                last_heartbeat = time.monotonic()
        session = store.get_session(session_id)
        if session is None:
            return
        if session.get("state") in TERMINAL_STATES and not events:
            return
        if time.monotonic() - last_heartbeat >= 15.0:
            yield ": heartbeat\n\n"
            last_heartbeat = time.monotonic()
        await asyncio.sleep(0.5)

