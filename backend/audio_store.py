"""Durable SQLite state for Audio2Video sessions and pipeline stages."""

from __future__ import annotations

from contextlib import contextmanager
import json
import hashlib
import logging
import math
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from .render_contract import IMAGE_GENERATION_SIZE, quality_for_template, template_for_slide
from .visual_review_contract import (
    VISUAL_REVIEW_CHECK_KEYS,
    VisualReviewValidationError,
    validate_frame_evidence,
    validate_review_attestation,
)

LOGGER = logging.getLogger(__name__)
SCHEMA_VERSION = 12
# These literals are retained only inside one-time migrations for databases
# created by the retired language mode. All current write/read validators reject
# them; they are never valid session state after migration.
LEGACY_LANGUAGE_MIGRATION_VALUES = ("both", "hinglish")
SESSION_ID_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
TERMINAL_STATES = frozenset({"completed", "partial", "failed", "cancelled"})
ACTIVE_STATES = frozenset({"queued", "inspecting", "transcribing", "planning", "generating_images", "reviewing_images", "compiling", "cancelling"})
STAGE_NAMES = frozenset({"inspecting", "transcribing", "planning", "generating_images", "reviewing_images", "compiling"})
STATE_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"inspecting", "cancelling", "failed", "cancelled"}),
    "inspecting": frozenset({"transcribing", "cancelling", "failed", "cancelled"}),
    "transcribing": frozenset({"planning", "cancelling", "failed", "cancelled"}),
    "planning": frozenset({"generating_images", "cancelling", "failed", "cancelled"}),
    "generating_images": frozenset({"reviewing_images", "compiling", "partial", "cancelling", "failed", "cancelled"}),
    "reviewing_images": frozenset({"queued", "compiling", "partial", "failed", "cancelling", "cancelled"}),
    "compiling": frozenset({"completed", "failed", "cancelling", "cancelled"}),
    "cancelling": frozenset({"cancelled"}),
    "partial": frozenset({"queued"}),
    "failed": frozenset({"queued"}),
    "cancelled": frozenset({"queued"}),
    "completed": frozenset(),
}


class StoreError(RuntimeError):
    code = "store_error"


class StoreCorruptionError(StoreError):
    code = "store_corrupt"


class StoreConflictError(StoreError):
    code = "store_conflict"


class InvalidStateTransition(StoreError):
    code = "invalid_state_transition"


def now_seconds() -> float:
    return time.time()


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decode_json(value: str | None, default: object) -> object:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _safe_limit(value: int, maximum: int = 500) -> int:
    try:
        return max(1, min(maximum, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 100


def _session_exclusion_clause(session_ids: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    excluded = tuple(dict.fromkeys(str(value).strip() for value in session_ids if str(value).strip()))
    if not excluded:
        return "", ()
    placeholders = ", ".join("?" for _ in excluded)
    return f" AND id NOT IN ({placeholders})", excluded


class AudioStore:
    """One SQLite owner for sessions, stages, images, usage, and events."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()
        try:
            self.path.chmod(0o600)
            self.path.parent.chmod(0o700)
        except OSError:
            # Windows ACLs or a restricted filesystem may not expose POSIX mode bits.
            pass

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(self.path, timeout=30, isolation_level="DEFERRED")
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            yield conn
            conn.commit()
        except sqlite3.DatabaseError as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.DatabaseError:
                    pass
            raise StoreCorruptionError(
                "The Audio2Video state database is unreadable or corrupt; preserve it and repair or choose a new state directory."
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def _initialize(self) -> None:
        try:
            with self._lock, self._connect() as conn:
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if version > SCHEMA_VERSION:
                    raise StoreCorruptionError(
                        f"The Audio2Video state database requires a newer schema (found {version})."
                    )
                if version == 0:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS sessions (
                            id TEXT PRIMARY KEY,
                            source_filename TEXT NOT NULL,
                            source_path TEXT NOT NULL,
                            source_sha256 TEXT NOT NULL,
                            custom_prompt TEXT NOT NULL DEFAULT '',
                            genre TEXT NOT NULL DEFAULT 'education',
                            transcription_language TEXT NOT NULL DEFAULT 'hindi',
                            transcription_provider_order_json TEXT NOT NULL DEFAULT '[]',
                            transcription_provider_used TEXT,
                            transcription_provider_attempts_json TEXT NOT NULL DEFAULT '[]',
                            model TEXT NOT NULL,
                            reasoning_effort TEXT NOT NULL,
                            state TEXT NOT NULL,
                            attempt INTEGER NOT NULL DEFAULT 1,
                            worker_lease TEXT,
                            lease_expires_at REAL,
                            cancel_requested INTEGER NOT NULL DEFAULT 0,
                            created_at REAL NOT NULL,
                            updated_at REAL NOT NULL,
                            finished_at REAL,
                            error_code TEXT,
                            error_message TEXT,
                            transcript_sha256 TEXT,
                            plan_sha256 TEXT,
                            image_map_sha256 TEXT,
                            video_sha256 TEXT
                        );

                        CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
                        CREATE INDEX IF NOT EXISTS idx_sessions_state ON sessions(state);

                        CREATE TABLE IF NOT EXISTS transcriptions (
                            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                            model TEXT NOT NULL,
                            provider TEXT NOT NULL DEFAULT 'local',
                            language TEXT NOT NULL DEFAULT 'hindi',
                            device TEXT NOT NULL,
                            duration_seconds REAL NOT NULL,
                            segment_count INTEGER NOT NULL DEFAULT 0,
                            completed_seconds REAL NOT NULL DEFAULT 0,
                            chunk_index INTEGER NOT NULL DEFAULT 0,
                            artifact_path TEXT NOT NULL,
                            artifact_sha256 TEXT,
                            status TEXT NOT NULL,
                            attempt INTEGER NOT NULL DEFAULT 1,
                            error_code TEXT,
                            error_message TEXT,
                            updated_at REAL NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS plans (
                            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                            request_key TEXT NOT NULL,
                            transcript_sha256 TEXT NOT NULL,
                            prompt_sha256 TEXT NOT NULL,
                            model TEXT NOT NULL,
                            reasoning_effort TEXT NOT NULL,
                            schema_version INTEGER NOT NULL,
                            plan_json TEXT NOT NULL,
                            artifact_path TEXT NOT NULL,
                            artifact_sha256 TEXT,
                            image_map_path TEXT NOT NULL,
                            image_map_sha256 TEXT,
                            slide_count INTEGER NOT NULL DEFAULT 0,
                            input_tokens INTEGER,
                            output_tokens INTEGER,
                            reasoning_tokens INTEGER,
                            cached_input_tokens INTEGER,
                            duration_ms INTEGER,
                            status TEXT NOT NULL,
                            attempt INTEGER NOT NULL DEFAULT 1,
                            error_code TEXT,
                            error_message TEXT,
                            updated_at REAL NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS images (
                            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                            number INTEGER NOT NULL,
                            start_seconds REAL NOT NULL,
                            end_seconds REAL NOT NULL,
                            topic TEXT NOT NULL,
                            image_prompt TEXT NOT NULL,
                            negative_prompt TEXT NOT NULL DEFAULT '',
                            overlay_json TEXT NOT NULL DEFAULT '{}',
                            source_segment_ids_json TEXT NOT NULL DEFAULT '[]',
                            prompt_sha256 TEXT NOT NULL,
                            request_key TEXT NOT NULL UNIQUE,
                            image_path TEXT NOT NULL,
                            preview_path TEXT,
                            preview_sha256 TEXT,
                            preview_index INTEGER,
                            provider_request_id TEXT,
                            provider_model TEXT,
                            provider_route TEXT,
                            model TEXT NOT NULL,
                            quality TEXT NOT NULL,
                            width INTEGER,
                            height INTEGER,
                            sha256 TEXT,
                            status TEXT NOT NULL,
                            attempts INTEGER NOT NULL DEFAULT 0,
                            error_code TEXT,
                            error_message TEXT,
                            updated_at REAL NOT NULL,
                            PRIMARY KEY(session_id, number)
                        );

                        CREATE INDEX IF NOT EXISTS idx_images_session_status ON images(session_id, status);

                        CREATE TABLE IF NOT EXISTS compilations (
                            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                            image_map_sha256 TEXT NOT NULL,
                            command_fingerprint TEXT NOT NULL,
                            output_path TEXT NOT NULL,
                            duration_seconds REAL,
                            width INTEGER,
                            height INTEGER,
                            fps TEXT,
                            audio_codec TEXT,
                            video_codec TEXT,
                            bytes INTEGER,
                            sha256 TEXT,
                            status TEXT NOT NULL,
                            attempt INTEGER NOT NULL DEFAULT 1,
                            error_code TEXT,
                            error_message TEXT,
                            updated_at REAL NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS visual_reviews (
                            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                            image_map_sha256 TEXT NOT NULL,
                            image_set_sha256 TEXT,
                            checks_json TEXT NOT NULL DEFAULT '{}',
                            frame_evidence_json TEXT NOT NULL DEFAULT '[]',
                            attestation TEXT,
                            status TEXT NOT NULL,
                            score REAL,
                            reviewer TEXT,
                            notes TEXT,
                            created_at REAL NOT NULL,
                            updated_at REAL NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS usage (
                            request_id TEXT PRIMARY KEY,
                            session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                            stage TEXT NOT NULL,
                            provider TEXT NOT NULL,
                            model TEXT NOT NULL,
                            reasoning_effort TEXT,
                            input_tokens INTEGER,
                            cached_input_tokens INTEGER,
                            output_tokens INTEGER,
                            reasoning_tokens INTEGER,
                            total_tokens INTEGER,
                            duration_ms INTEGER,
                            ttfb_ms INTEGER,
                            created_at REAL NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS events (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                            stage TEXT NOT NULL,
                            kind TEXT NOT NULL,
                            payload_json TEXT NOT NULL DEFAULT '{}',
                            created_at REAL NOT NULL
                        );

                        CREATE INDEX IF NOT EXISTS idx_events_session_id ON events(session_id, id);
                        PRAGMA user_version = 10;
                        """
                    )
                elif version == 1:
                    conn.executescript(
                        """
                        ALTER TABLE sessions ADD COLUMN transcription_language TEXT NOT NULL DEFAULT 'hindi';
                        ALTER TABLE sessions ADD COLUMN transcription_provider_order_json TEXT NOT NULL DEFAULT '[]';
                        ALTER TABLE sessions ADD COLUMN transcription_provider_used TEXT;
                        ALTER TABLE sessions ADD COLUMN transcription_provider_attempts_json TEXT NOT NULL DEFAULT '[]';
                        ALTER TABLE transcriptions ADD COLUMN provider TEXT NOT NULL DEFAULT 'local';
                        ALTER TABLE transcriptions ADD COLUMN language TEXT NOT NULL DEFAULT 'hindi';
                        ALTER TABLE transcriptions ADD COLUMN completed_seconds REAL NOT NULL DEFAULT 0;
                        ALTER TABLE transcriptions ADD COLUMN chunk_index INTEGER NOT NULL DEFAULT 0;
                        ALTER TABLE images ADD COLUMN preview_path TEXT;
                        ALTER TABLE images ADD COLUMN preview_sha256 TEXT;
                        ALTER TABLE images ADD COLUMN preview_index INTEGER;
                         -- Historical-only migration: current runtime values are Hindi or English.
                         UPDATE sessions SET transcription_language = 'hindi' WHERE lower(transcription_language) IN ('both', 'hinglish');
                         UPDATE transcriptions SET language = 'hindi' WHERE lower(language) IN ('both', 'hinglish');
                         CREATE TABLE IF NOT EXISTS visual_reviews (
                             session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                             image_map_sha256 TEXT NOT NULL,
                             status TEXT NOT NULL,
                             score REAL,
                             reviewer TEXT,
                             notes TEXT,
                             created_at REAL NOT NULL,
                             updated_at REAL NOT NULL
                         );
                         PRAGMA user_version = 5;
                        """
                    )
                elif version == 2:
                    conn.executescript(
                        """
                        ALTER TABLE images ADD COLUMN preview_path TEXT;
                        ALTER TABLE images ADD COLUMN preview_sha256 TEXT;
                        ALTER TABLE images ADD COLUMN preview_index INTEGER;
                         -- Historical-only migration: current runtime values are Hindi or English.
                         UPDATE sessions SET transcription_language = 'hindi' WHERE lower(transcription_language) IN ('both', 'hinglish');
                         UPDATE transcriptions SET language = 'hindi' WHERE lower(language) IN ('both', 'hinglish');
                         CREATE TABLE IF NOT EXISTS visual_reviews (
                             session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                             image_map_sha256 TEXT NOT NULL,
                             status TEXT NOT NULL,
                             score REAL,
                             reviewer TEXT,
                             notes TEXT,
                             created_at REAL NOT NULL,
                             updated_at REAL NOT NULL
                         );
                         PRAGMA user_version = 5;
                        """
                    )
                elif version == 3:
                    conn.executescript(
                        """
                         -- Historical-only migration: current runtime values are Hindi or English.
                         UPDATE sessions SET transcription_language = 'hindi' WHERE lower(transcription_language) IN ('both', 'hinglish');
                         UPDATE transcriptions SET language = 'hindi' WHERE lower(language) IN ('both', 'hinglish');
                         CREATE TABLE IF NOT EXISTS visual_reviews (
                             session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                             image_map_sha256 TEXT NOT NULL,
                             status TEXT NOT NULL,
                             score REAL,
                             reviewer TEXT,
                             notes TEXT,
                             created_at REAL NOT NULL,
                             updated_at REAL NOT NULL
                         );
                         PRAGMA user_version = 5;
                        """
                    )
                elif version == 4:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS visual_reviews (
                            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                            image_map_sha256 TEXT NOT NULL,
                            status TEXT NOT NULL,
                            score REAL,
                            reviewer TEXT,
                            notes TEXT,
                            created_at REAL NOT NULL,
                            updated_at REAL NOT NULL
                        );
                        PRAGMA user_version = 5;
                        """
                    )
                elif version in {5, 6, 7, 8}:
                    # v5 is the first schema used by the current planner. Add
                    # provenance and review fields without touching session
                    # files or historical output. Column checks make a
                    # partially applied migration recoverable.
                    image_columns = {
                        str(row[1]) for row in conn.execute("PRAGMA table_info(images)").fetchall()
                    }
                    if "provider_model" not in image_columns:
                        conn.execute("ALTER TABLE images ADD COLUMN provider_model TEXT")
                    if "provider_route" not in image_columns:
                        conn.execute("ALTER TABLE images ADD COLUMN provider_route TEXT")
                    review_columns = {
                        str(row[1]) for row in conn.execute("PRAGMA table_info(visual_reviews)").fetchall()
                    }
                    if "image_set_sha256" not in review_columns:
                        conn.execute("ALTER TABLE visual_reviews ADD COLUMN image_set_sha256 TEXT")
                    if "checks_json" not in review_columns:
                        conn.execute("ALTER TABLE visual_reviews ADD COLUMN checks_json TEXT NOT NULL DEFAULT '{}'")
                    if "frame_evidence_json" not in review_columns:
                        conn.execute("ALTER TABLE visual_reviews ADD COLUMN frame_evidence_json TEXT NOT NULL DEFAULT '[]'")
                    if "attestation" not in review_columns:
                        conn.execute("ALTER TABLE visual_reviews ADD COLUMN attestation TEXT")
                    session_columns = {
                        str(row[1]) for row in conn.execute("PRAGMA table_info(sessions)").fetchall()
                    }
                    if "genre" not in session_columns:
                        conn.execute("ALTER TABLE sessions ADD COLUMN genre TEXT NOT NULL DEFAULT 'education'")
                    conn.execute("PRAGMA user_version = 10")
                elif version == 9:
                    session_columns = {
                        str(row[1]) for row in conn.execute("PRAGMA table_info(sessions)").fetchall()
                    }
                    if "genre" not in session_columns:
                        conn.execute("ALTER TABLE sessions ADD COLUMN genre TEXT NOT NULL DEFAULT 'education'")
                    conn.execute("PRAGMA user_version = 10")
                elif version < 10:
                    raise StoreCorruptionError("The Audio2Video state database has an unsupported migration state.")
                if version < 11:
                    # Existing sessions retain their original release choice.
                    session_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(sessions)")}
                    if "visual_review_required" not in session_columns:
                        conn.execute("ALTER TABLE sessions ADD COLUMN visual_review_required INTEGER NOT NULL DEFAULT 1 CHECK (visual_review_required IN (0, 1))")
                    conn.execute("PRAGMA user_version = 11")
                if version < 12:
                    image_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(images)")}
                    if "generation_context_sha256" not in image_columns:
                        conn.execute("ALTER TABLE images ADD COLUMN generation_context_sha256 TEXT")
                    conn.execute("PRAGMA user_version = 12")
        except StoreError:
            raise
        except (OSError, sqlite3.DatabaseError) as exc:
            raise StoreCorruptionError("The Audio2Video state database could not be opened safely.") from exc

    @staticmethod
    def new_session_id() -> str:
        letters = "".join(secrets.choice(SESSION_ID_ALPHABET) for _ in range(4))
        digits = "".join(str(secrets.randbelow(10)) for _ in range(4))
        return letters + digits

    def allocate_session_id(self) -> str:
        with self._lock, self._connect() as conn:
            for _ in range(100):
                value = self.new_session_id()
                if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (value,)).fetchone() is None:
                    return value
        raise StoreConflictError("Could not allocate a unique session identifier.")

    @staticmethod
    def _decode_session(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["cancel_requested"] = bool(item.get("cancel_requested"))
        item["visual_review_required"] = bool(item["visual_review_required"])
        item["transcription_provider_order"] = _decode_json(item.pop("transcription_provider_order_json", None), [])
        item["transcription_provider_attempts"] = _decode_json(item.pop("transcription_provider_attempts_json", None), [])
        return item

    def create_session(self, *, session_id: str, source_filename: str, source_path: str,
                       source_sha256: str, custom_prompt: str, model: str,
                       reasoning_effort: str, transcription_language: str = "hindi",
                       transcription_provider_order: list[str] | None = None,
                       genre: str = "education", visual_review_required: bool = False) -> dict[str, Any]:
        if type(visual_review_required) is not bool:
            raise StoreError("Visual review selection must be a boolean.")
        normalized_language = str(transcription_language or "").strip().casefold()
        if normalized_language not in {"hindi", "english"}:
            raise StoreError("Transcription language must be Hindi or English.")
        normalized_genre = str(genre or "education").strip().casefold()
        if (
            not normalized_genre
            or normalized_genre.startswith("-")
            or normalized_genre.endswith("-")
            or any(not (character.isalnum() or character == "-") for character in normalized_genre)
        ):
            raise StoreError("Genre must be a safe local module ID.")
        now = now_seconds()
        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, source_filename, source_path, source_sha256, custom_prompt,
                        genre, transcription_language, transcription_provider_order_json,
                        model, reasoning_effort, visual_review_required, state, attempt, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 1, ?, ?)
                    """,
                     (session_id, source_filename, source_path, source_sha256,
                      custom_prompt, normalized_genre, normalized_language,
                     _json(transcription_provider_order or []), model,
                     reasoning_effort, int(visual_review_required), now, now),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreConflictError("The session identifier was already committed.") from exc
        return self.get_session(session_id)  # type: ignore[return-value]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._decode_session(row)

    def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        bounded = _safe_limit(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (bounded,)).fetchall()
        return [item for row in rows if (item := self._decode_session(row)) is not None]

    def active_sessions(self, *, exclude_session_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        exclusion_sql, excluded = _session_exclusion_clause(exclude_session_ids)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE state NOT IN ('completed','partial','failed','cancelled','reviewing_images')"
                + exclusion_sql
                + " ORDER BY created_at ASC",
                excluded,
            ).fetchall()
        return [item for row in rows if (item := self._decode_session(row)) is not None]

    def transition(self, session_id: str, state: str, *, lease_id: str | None = None,
                   allow_recovery: bool = False) -> dict[str, Any]:
        if state not in STATE_TRANSITIONS:
            raise InvalidStateTransition(f"Unknown session state: {state}")
        now = now_seconds()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT state, worker_lease FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise StoreError("Session does not exist.")
            current = str(row["state"])
            if not allow_recovery and state not in STATE_TRANSITIONS.get(current, frozenset()):
                if current != state:
                    raise InvalidStateTransition(f"Cannot move session from {current} to {state}.")
            if lease_id is not None and row["worker_lease"] not in {None, lease_id}:
                raise StoreConflictError("A newer worker owns this session.")
            finished = now if state in TERMINAL_STATES else None
            conn.execute(
                "UPDATE sessions SET state = ?, updated_at = ?, finished_at = COALESCE(?, finished_at), worker_lease = CASE WHEN ? THEN NULL ELSE worker_lease END, lease_expires_at = CASE WHEN ? THEN NULL ELSE lease_expires_at END WHERE id = ?",
                (state, now, finished, state in TERMINAL_STATES, state in TERMINAL_STATES, session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def set_error(self, session_id: str, *, code: str, message: str,
                  state: str = "failed", lease_id: str | None = None) -> dict[str, Any]:
        if state not in TERMINAL_STATES:
            raise StoreError("Error state must be terminal or partial.")
        now = now_seconds()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT worker_lease FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise StoreError("Session does not exist.")
            if lease_id is not None and row["worker_lease"] not in {None, lease_id}:
                raise StoreConflictError("A newer worker owns this session.")
            conn.execute(
                "UPDATE sessions SET state = ?, error_code = ?, error_message = ?, updated_at = ?, finished_at = ?, worker_lease = NULL, lease_expires_at = NULL WHERE id = ?",
                (state, str(code)[:120], str(message)[:1000], now, now, session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def update_hashes(self, session_id: str, **hashes: str | None) -> None:
        allowed = {"transcript_sha256", "plan_sha256", "image_map_sha256", "video_sha256"}
        if any(key not in allowed for key in hashes):
            raise StoreError("Unsupported session hash field.")
        if not hashes:
            return
        assignments = ", ".join(f"{key} = ?" for key in hashes)
        values = [hashes[key] for key in hashes] + [now_seconds(), session_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE sessions SET {assignments}, updated_at = ? WHERE id = ?", values)

    def claim_session(self, session_id: str, lease_id: str, *, lease_seconds: float = 60.0) -> dict[str, Any] | None:
        now = now_seconds()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None or str(row["state"]) in TERMINAL_STATES:
                return None
            owner = row["worker_lease"]
            expiry = float(row["lease_expires_at"] or 0.0)
            if owner and owner != lease_id and expiry > now:
                return None
            conn.execute(
                "UPDATE sessions SET worker_lease = ?, lease_expires_at = ?, updated_at = ? WHERE id = ?",
                (lease_id, now + max(10.0, lease_seconds), now, session_id),
            )
        return self.get_session(session_id)

    def renew_lease(self, session_id: str, lease_id: str, *, lease_seconds: float = 60.0) -> bool:
        with self._lock, self._connect() as conn:
            result = conn.execute(
                "UPDATE sessions SET lease_expires_at = ?, updated_at = ? WHERE id = ? AND worker_lease = ?",
                (now_seconds() + max(10.0, lease_seconds), now_seconds(), session_id, lease_id),
            )
        return result.rowcount > 0

    def release_lease(self, session_id: str, lease_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET worker_lease = NULL, lease_expires_at = NULL, updated_at = ? WHERE id = ? AND worker_lease = ?",
                (now_seconds(), session_id, lease_id),
            )

    def recover_leases(self, *, exclude_session_ids: tuple[str, ...] = ()) -> int:
        exclusion_sql, excluded = _session_exclusion_clause(exclude_session_ids)
        now = now_seconds()
        with self._lock, self._connect() as conn:
            result = conn.execute(
                "UPDATE sessions SET state = CASE WHEN state = 'cancelling' THEN 'cancelled' ELSE 'queued' END, worker_lease = NULL, lease_expires_at = NULL, cancel_requested = CASE WHEN state = 'cancelling' THEN 0 ELSE cancel_requested END, updated_at = ? WHERE state NOT IN ('completed','partial','failed','cancelled','reviewing_images')"
                + exclusion_sql
                + " AND (worker_lease IS NULL OR lease_expires_at IS NULL OR lease_expires_at <= ?)",
                (now, *excluded, now),
            )
        return result.rowcount

    def request_cancel(self, session_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT state FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise StoreError("Session does not exist.")
            state = str(row["state"])
            if state in TERMINAL_STATES:
                return self.get_session(session_id)  # type: ignore[return-value]
            if state == "reviewing_images":
                now = now_seconds()
                conn.execute(
                    "UPDATE sessions SET state = 'cancelled', cancel_requested = 0, finished_at = ?, updated_at = ?, worker_lease = NULL, lease_expires_at = NULL WHERE id = ?",
                    (now, now, session_id),
                )
                return self.get_session(session_id)  # type: ignore[return-value]
            conn.execute(
                "UPDATE sessions SET cancel_requested = 1, state = 'cancelling', updated_at = ? WHERE id = ?",
                (now_seconds(), session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def is_cancel_requested(self, session_id: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT cancel_requested FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return bool(row and row[0])

    def reset_for_retry(self, session_id: str, *, preserve_transcript: bool = False) -> dict[str, Any]:
        now = now_seconds()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT state, attempt FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise StoreError("Session does not exist.")
            if str(row["state"]) not in TERMINAL_STATES and str(row["state"]) != "reviewing_images":
                raise StoreConflictError("Only a terminal session or a blocked visual-review session can be retried.")
            # A retry is a new current-contract attempt. Revoke all dependent
            # database identity before queueing it. Historical files remain on
            # disk, but cannot be served as the current plan or render.
            conn.execute("DELETE FROM images WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM compilations WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM visual_reviews WHERE session_id = ?", (session_id,))
            # Planning repairs do not change the source transcript. Keep its
            # completed row so _reusable_transcript can verify its artifact
            # hash and skip repeating the slow transcription stage. If the row
            # or artifact is invalid, the normal worker path transcribes again.
            transcript_row = conn.execute(
                "SELECT status, artifact_sha256 FROM transcriptions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            keep_transcript = bool(
                preserve_transcript
                and transcript_row is not None
                and str(transcript_row["status"] or "") == "complete"
                and str(transcript_row["artifact_sha256"] or "")
            )
            if not keep_transcript:
                conn.execute("DELETE FROM transcriptions WHERE session_id = ?", (session_id,))
            conn.execute(
                "UPDATE plans SET status = 'stale', artifact_sha256 = NULL, image_map_sha256 = NULL, plan_json = '{}', updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            provider_reset = "" if keep_transcript else ", transcription_provider_used = NULL, transcription_provider_attempts_json = '[]'"
            conn.execute(
                "UPDATE sessions SET state = 'queued', attempt = ?, cancel_requested = 0, worker_lease = NULL, lease_expires_at = NULL, error_code = NULL, error_message = NULL, finished_at = NULL, plan_sha256 = NULL, image_map_sha256 = NULL, video_sha256 = NULL" + provider_reset + ", updated_at = ? WHERE id = ?",
                (int(row["attempt"]) + 1, now, session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def reset_for_image_retry(self, session_id: str) -> dict[str, Any]:
        """Queue only the image stage when its committed plan is still valid.

        A provider quota or image-route failure must not throw away a valid
        transcript and Stage 2 plan.  The retained plan is the durable resume
        point; image rows, review, and compilation are the dependent state.
        """

        retryable = {
            "image_generation_failed", "image_generation_partial",
            "image_generation_unavailable", "image_quota_exhausted",
            "image_rate_limited", "pipeline_failed", "compiler_failed", "compiler_timeout",
        }
        now = now_seconds()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT state, attempt, error_code FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                raise StoreError("Session does not exist.")
            if str(row["state"]) not in TERMINAL_STATES and str(row["state"]) != "reviewing_images":
                raise StoreConflictError("Only a terminal image-stage failure can resume image generation.")
            if str(row["error_code"] or "") not in retryable:
                raise StoreConflictError("This session does not have a resumable image-stage failure.")
            plan = conn.execute(
                "SELECT status, attempt, artifact_sha256, image_map_sha256 FROM plans WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if (
                plan is None
                or str(plan["status"] or "") != "complete"
                or not str(plan["artifact_sha256"] or "")
                or not str(plan["image_map_sha256"] or "")
            ):
                raise StoreConflictError("The committed Stage 2 plan is not available for an image-only resume.")
            try:
                plan_attempt = int(plan["attempt"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise StoreConflictError("The committed Stage 2 plan has no valid attempt provenance.") from exc
            # Keep image rows: seed_images validates their request keys, and
            # the worker verifies dimensions and artifact hashes before reuse.
            # Deleting them here discards committed provider provenance and
            # turns a missing-frame retry into regeneration of the whole deck.
            conn.execute("DELETE FROM compilations WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM visual_reviews WHERE session_id = ?", (session_id,))
            conn.execute(
                "UPDATE sessions SET state = 'queued', attempt = ?, cancel_requested = 0, worker_lease = NULL, lease_expires_at = NULL, error_code = NULL, error_message = NULL, finished_at = NULL, video_sha256 = NULL, updated_at = ? WHERE id = ?",
                (plan_attempt, now, session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def invalidate_plan_dependents(self, session_id: str) -> None:
        """Revoke artifacts from an older plan while preserving their files."""

        now = now_seconds()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM images WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM compilations WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM visual_reviews WHERE session_id = ?", (session_id,))
            conn.execute(
                "UPDATE sessions SET plan_sha256 = NULL, image_map_sha256 = NULL, video_sha256 = NULL, updated_at = ? WHERE id = ?",
                (now, session_id),
            )

    def upsert_transcription(self, session_id: str, *, model: str, device: str,
                             duration_seconds: float, segment_count: int,
                             artifact_path: str, artifact_sha256: str | None,
                             status: str, attempt: int, error_code: str | None = None,
                             error_message: str | None = None,
                             provider: str = "local", language: str = "hindi",
                             completed_seconds: float = 0.0, chunk_index: int = 0) -> None:
        normalized_language = str(language or "").strip().casefold()
        if normalized_language not in {"hindi", "english"}:
            raise StoreError("Transcription language must be Hindi or English.")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO transcriptions (
                    session_id, model, provider, language, device, duration_seconds,
                    segment_count, completed_seconds, chunk_index,
                    artifact_path, artifact_sha256, status, attempt, error_code,
                    error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    model=excluded.model, device=excluded.device,
                    provider=excluded.provider, language=excluded.language,
                    duration_seconds=excluded.duration_seconds,
                    segment_count=excluded.segment_count,
                    completed_seconds=excluded.completed_seconds,
                    chunk_index=excluded.chunk_index,
                    artifact_path=excluded.artifact_path,
                    artifact_sha256=excluded.artifact_sha256,
                    status=excluded.status, attempt=excluded.attempt,
                    error_code=excluded.error_code,
                    error_message=excluded.error_message,
                    updated_at=excluded.updated_at
                """,
                (session_id, model, provider, normalized_language, device, float(duration_seconds),
                 int(segment_count), float(completed_seconds), int(chunk_index), artifact_path,
                 artifact_sha256, status, int(attempt), error_code, error_message, now_seconds()),
            )

    def get_transcription(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM transcriptions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row is not None else None

    def update_transcription_selection(self, session_id: str, *, provider_used: str | None = None,
                                       provider_attempts: list[dict[str, Any]] | None = None) -> None:
        fields: list[str] = ["updated_at = ?"]
        values: list[Any] = [now_seconds()]
        if provider_used is not None:
            fields.append("transcription_provider_used = ?")
            values.append(str(provider_used))
        if provider_attempts is not None:
            fields.append("transcription_provider_attempts_json = ?")
            values.append(_json(provider_attempts))
        values.append(session_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE sessions SET {', '.join(fields)} WHERE id = ?", values)

    def upsert_plan(self, session_id: str, *, request_key: str, transcript_sha256: str,
                    prompt_sha256: str, model: str, reasoning_effort: str,
                    schema_version: int, plan: dict[str, Any], artifact_path: str,
                    artifact_sha256: str | None, image_map_path: str,
                    image_map_sha256: str | None, slide_count: int,
                    status: str, attempt: int, input_tokens: int | None = None,
                    output_tokens: int | None = None, reasoning_tokens: int | None = None,
                    cached_input_tokens: int | None = None, duration_ms: int | None = None,
                    error_code: str | None = None, error_message: str | None = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO plans (
                    session_id, request_key, transcript_sha256, prompt_sha256, model,
                    reasoning_effort, schema_version, plan_json, artifact_path,
                    artifact_sha256, image_map_path, image_map_sha256, slide_count,
                    input_tokens, output_tokens, reasoning_tokens, cached_input_tokens,
                    duration_ms, status, attempt, error_code, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    request_key=excluded.request_key, transcript_sha256=excluded.transcript_sha256,
                    prompt_sha256=excluded.prompt_sha256, model=excluded.model,
                    reasoning_effort=excluded.reasoning_effort, schema_version=excluded.schema_version,
                    plan_json=excluded.plan_json, artifact_path=excluded.artifact_path,
                    artifact_sha256=excluded.artifact_sha256, image_map_path=excluded.image_map_path,
                    image_map_sha256=excluded.image_map_sha256, slide_count=excluded.slide_count,
                    input_tokens=excluded.input_tokens, output_tokens=excluded.output_tokens,
                    reasoning_tokens=excluded.reasoning_tokens, cached_input_tokens=excluded.cached_input_tokens,
                    duration_ms=excluded.duration_ms, status=excluded.status, attempt=excluded.attempt,
                    error_code=excluded.error_code, error_message=excluded.error_message,
                    updated_at=excluded.updated_at
                """,
                (session_id, request_key, transcript_sha256, prompt_sha256, model,
                 reasoning_effort, int(schema_version), _json(plan), artifact_path,
                 artifact_sha256, image_map_path, image_map_sha256, int(slide_count),
                 input_tokens, output_tokens, reasoning_tokens, cached_input_tokens,
                 duration_ms, status, int(attempt), error_code, error_message, now_seconds()),
            )

    def get_plan(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM plans WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["plan"] = _decode_json(item.pop("plan_json", None), {})
        return item

    def set_plan_error(self, session_id: str, *, code: str, message: str) -> None:
        """Close a plan row that failed before its commit boundary.

        A session failure and its in-flight plan row are one durable state
        transition.  Leaving the row as ``running`` after Stage 2 raises
        makes the dashboard report a live plan even though the session is
        terminal.  The status guard preserves a genuinely committed plan if
        a later render-stage operation fails.
        """

        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE plans SET status = 'failed', error_code = ?, error_message = ?, updated_at = ? WHERE session_id = ? AND status = 'running'",
                (str(code)[:120], str(message)[:1000], now_seconds(), session_id),
            )

    def update_plan_image_map_hash(self, session_id: str, image_map_sha256: str) -> None:
        """Bind the plan row to the finalized map that includes frame hashes."""

        value = str(image_map_sha256 or "")
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise StoreError("The image-map hash must be a lowercase SHA-256 digest.")
        with self._lock, self._connect() as conn:
            result = conn.execute(
                "UPDATE plans SET image_map_sha256 = ?, updated_at = ? WHERE session_id = ?",
                (value, now_seconds(), session_id),
            )
            if result.rowcount != 1:
                raise StoreError("The session has no committed plan to bind to its image map.")

    def seed_images(self, session_id: str, slides: list[dict[str, Any]], *, plan_hash: str,
                    model: str, attempt: int) -> None:
        now = now_seconds()
        with self._lock, self._connect() as conn:
            for slide in slides:
                number = int(slide["number"])
                slide_quality = quality_for_template(template_for_slide(slide))
                prompt_sha256 = str(slide.get("prompt_sha256") or hashlib.sha256(
                    str(slide["image_prompt"]).encode("utf-8")
                ).hexdigest())
                legacy_key = f"{session_id}:{number}:{plan_hash}:{prompt_sha256}:{model}:{slide_quality}:{IMAGE_GENERATION_SIZE}:attempt-{max(1, int(attempt))}"
                context_hash = str(slide.get("generation_context_sha256") or "")
                prior = conn.execute("SELECT * FROM images WHERE session_id = ? AND number = ?", (session_id, number)).fetchone()
                if context_hash:
                    if len(context_hash) != 64 or any(c not in "0123456789abcdef" for c in context_hash):
                        raise StoreError("Image generation context must have a valid SHA-256 binding.")
                    payload = {
                        "prompt": str(slide["image_prompt"]), "negative": str(slide.get("negative_prompt") or ""),
                        "context": context_hash, "source_ids": slide.get("source_segment_ids") or [],
                        "window": [float(slide["start_seconds"]), float(slide["end_seconds"])],
                        "overlay": slide.get("overlay") or {},
                    }
                    prompt_sha256 = hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()
                request_key = f"{session_id}:{number}:{plan_hash}:{prompt_sha256}:{model}:{slide_quality}:{IMAGE_GENERATION_SIZE}:attempt-{max(1, int(attempt))}"
                if context_hash and prior and prior["status"] == "complete" and prior["model"] == model and prior["quality"] == slide_quality:
                    same_payload = prior["generation_context_sha256"] == context_hash and prior["prompt_sha256"] == prompt_sha256
                    # Legacy provenance can be backfilled only against the
                    # exact original parent, never a changed plan or policy.
                    legacy_payload = (
                        not prior["generation_context_sha256"] and prior["request_key"] == legacy_key
                        and prior["image_prompt"] == str(slide["image_prompt"])
                        and prior["negative_prompt"] == str(slide.get("negative_prompt") or "")
                        and prior["source_segment_ids_json"] == _json(slide.get("source_segment_ids") or [])
                        and prior["overlay_json"] == _json(slide.get("overlay") or {})
                        and prior["start_seconds"] == float(slide["start_seconds"])
                        and prior["end_seconds"] == float(slide["end_seconds"])
                    )
                    if same_payload or legacy_payload:
                        request_key = prior["request_key"]  # Keep the genuine generation origin.
                conn.execute(
                    """
                    INSERT INTO images (
                        session_id, number, start_seconds, end_seconds, topic,
                        image_prompt, negative_prompt, overlay_json, source_segment_ids_json,
                        prompt_sha256, request_key, image_path, model, quality, generation_context_sha256,
                        preview_path, preview_sha256, preview_index, status, attempts, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 'queued', 0, ?)
                    ON CONFLICT(session_id, number) DO UPDATE SET
                        start_seconds=excluded.start_seconds, end_seconds=excluded.end_seconds,
                        topic=excluded.topic, image_prompt=excluded.image_prompt,
                        negative_prompt=excluded.negative_prompt, overlay_json=excluded.overlay_json,
                        source_segment_ids_json=excluded.source_segment_ids_json,
                        prompt_sha256=excluded.prompt_sha256, request_key=excluded.request_key,
                        image_path=excluded.image_path, model=excluded.model,
                        quality=excluded.quality,
                        generation_context_sha256=excluded.generation_context_sha256,
                        preview_path=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.preview_path ELSE NULL END,
                        preview_sha256=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.preview_sha256 ELSE NULL END,
                        preview_index=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.preview_index ELSE NULL END,
                        status=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN 'complete' ELSE 'queued' END,
                        provider_request_id=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.provider_request_id ELSE NULL END,
                        provider_model=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.provider_model ELSE NULL END,
                        provider_route=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.provider_route ELSE NULL END,
                        width=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.width ELSE NULL END,
                        height=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.height ELSE NULL END,
                        sha256=CASE WHEN images.request_key = excluded.request_key AND images.status = 'complete' THEN images.sha256 ELSE NULL END,
                        error_code=NULL, error_message=NULL,
                        attempts=CASE WHEN images.request_key = excluded.request_key THEN images.attempts ELSE 0 END,
                        updated_at=excluded.updated_at
                    """,
                    (session_id, number, float(slide["start_seconds"]), float(slide["end_seconds"]),
                     str(slide["topic"]), str(slide["image_prompt"]), str(slide.get("negative_prompt") or ""),
                     _json(slide.get("overlay") or {}), _json(slide.get("source_segment_ids") or []),
                     prompt_sha256,
                     request_key,
                     f"images/{number:03d}.png", model, slide_quality, context_hash or None, now),
                )

    @staticmethod
    def _decode_image(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["overlay"] = _decode_json(item.pop("overlay_json", None), {})
        item["source_segment_ids"] = _decode_json(item.pop("source_segment_ids_json", None), [])
        return item

    def get_image(self, session_id: str, number: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM images WHERE session_id = ? AND number = ?", (session_id, int(number))).fetchone()
        return self._decode_image(row)

    def list_images(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM images WHERE session_id = ? ORDER BY number", (session_id,)).fetchall()
        return [item for row in rows if (item := self._decode_image(row)) is not None]

    def set_image_status(self, session_id: str, number: int, *, status: str,
                         attempts: int | None = None, sha256: str | None = None,
                         provider_request_id: str | None = None, width: int | None = None,
                         height: int | None = None, provider_model: str | None = None,
                         provider_route: str | None = None, error_code: str | None = None,
                         error_message: str | None = None, clear_error: bool = False) -> None:
        fields = ["status = ?", "updated_at = ?"]
        values: list[Any] = [status, now_seconds()]
        for name, value in (("attempts", attempts), ("sha256", sha256),
                            ("provider_request_id", provider_request_id), ("width", width),
                            ("height", height), ("provider_model", provider_model),
                            ("provider_route", provider_route), ("error_code", error_code),
                            ("error_message", error_message)):
            if value is not None:
                fields.append(f"{name} = ?")
                values.append(value)
        if clear_error:
            fields.extend(["error_code = NULL", "error_message = NULL"])
        if status == "running":
            # A new provider attempt must not expose bytes from the prior
            # attempt as a live current preview or committed frame.
            fields.extend([
                "preview_path = NULL", "preview_sha256 = NULL", "preview_index = NULL",
                "sha256 = NULL", "width = NULL", "height = NULL",
                "provider_request_id = NULL", "provider_model = NULL", "provider_route = NULL",
            ])
        if status == "complete":
            fields.extend(["preview_path = NULL", "preview_sha256 = NULL", "preview_index = NULL"])
        values.extend([session_id, int(number)])
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE images SET {', '.join(fields)} WHERE session_id = ? AND number = ?", values)

    def set_image_preview(self, session_id: str, number: int, *, path: str,
                          sha256: str, index: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE images SET preview_path = ?, preview_sha256 = ?, preview_index = ?, updated_at = ? WHERE session_id = ? AND number = ?",
                (str(path), str(sha256), int(index), now_seconds(), session_id, int(number)),
            )

    def upsert_compilation(self, session_id: str, *, image_map_sha256: str,
                           command_fingerprint: str, output_path: str,
                           status: str, attempt: int, duration_seconds: float | None = None,
                           width: int | None = None, height: int | None = None,
                           fps: str | None = None, audio_codec: str | None = None,
                           video_codec: str | None = None, bytes_size: int | None = None,
                           sha256: str | None = None, error_code: str | None = None,
                           error_message: str | None = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO compilations (
                    session_id, image_map_sha256, command_fingerprint, output_path,
                    duration_seconds, width, height, fps, audio_codec, video_codec,
                    bytes, sha256, status, attempt, error_code, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    image_map_sha256=excluded.image_map_sha256,
                    command_fingerprint=excluded.command_fingerprint,
                    output_path=excluded.output_path, duration_seconds=excluded.duration_seconds,
                    width=excluded.width, height=excluded.height, fps=excluded.fps,
                    audio_codec=excluded.audio_codec, video_codec=excluded.video_codec,
                    bytes=excluded.bytes, sha256=excluded.sha256, status=excluded.status,
                    attempt=excluded.attempt, error_code=excluded.error_code,
                    error_message=excluded.error_message, updated_at=excluded.updated_at
                """,
                (session_id, image_map_sha256, command_fingerprint, output_path,
                 duration_seconds, width, height, fps, audio_codec, video_codec,
                 bytes_size, sha256, status, int(attempt), error_code, error_message, now_seconds()),
            )

    def get_compilation(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM compilations WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row is not None else None

    def upsert_visual_review(self, session_id: str, *, image_map_sha256: str,
                             image_set_sha256: str | None = None,
                             status: str, score: float | None = None,
                             reviewer: str | None = None, notes: str | None = None,
                             checks: dict[str, bool] | None = None,
                             frame_evidence: list[dict[str, Any]] | None = None,
                             attestation: str | None = None) -> None:
        allowed = {"pending", "passed", "needs_revision", "rejected"}
        if status not in allowed:
            raise StoreError("Unknown visual-review status.")
        if status != "pending":
            try:
                numeric_score = float(score)
            except (TypeError, ValueError, OverflowError) as exc:
                raise StoreError("A completed visual review needs a numeric score from 0 to 100.") from exc
            if not math.isfinite(numeric_score) or not 0 <= numeric_score <= 100:
                raise StoreError("A completed visual review score must be between 0 and 100.")
            if not str(reviewer or "").strip() or len(str(reviewer).strip()) > 120:
                raise StoreError("A completed visual review needs a reviewer name or role.")
            if not str(notes or "").strip() or len(str(notes).strip()) > 2000:
                raise StoreError("A completed visual review needs bounded review notes.")
            if status == "passed" and numeric_score <= 80:
                raise StoreError("A passing visual review must score above 80.")
        normalized_checks = {
            str(key): value
            for key, value in (checks or {}).items()
            if isinstance(key, str) and isinstance(value, bool)
        }
        if status != "pending" and set(normalized_checks) != set(VISUAL_REVIEW_CHECK_KEYS):
            raise StoreError("A completed visual review must include every checklist item.")
        if status == "passed" and not all(normalized_checks.values()):
            raise StoreError("A passing visual review requires every checklist item to be checked.")
        normalized_evidence: list[dict[str, Any]] = []
        normalized_attestation: str | None = None
        if status != "pending":
            try:
                normalized_evidence = validate_frame_evidence(
                    frame_evidence, self.list_images(session_id),
                    require_all_true=status == "passed",
                )
                normalized_attestation = validate_review_attestation(attestation)
            except VisualReviewValidationError as exc:
                raise StoreError(str(exc)) from exc
        elif frame_evidence:
            try:
                normalized_evidence = validate_frame_evidence(frame_evidence)
            except VisualReviewValidationError as exc:
                raise StoreError(str(exc)) from exc
        now = now_seconds()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO visual_reviews (
                    session_id, image_map_sha256, image_set_sha256, checks_json,
                    frame_evidence_json, attestation, status, score, reviewer, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    image_map_sha256=excluded.image_map_sha256, status=excluded.status,
                    image_set_sha256=excluded.image_set_sha256,
                    checks_json=excluded.checks_json,
                    frame_evidence_json=excluded.frame_evidence_json,
                    attestation=excluded.attestation,
                    score=excluded.score, reviewer=excluded.reviewer, notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (session_id, str(image_map_sha256), str(image_set_sha256 or "") or None,
                 json.dumps(normalized_checks, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                 json.dumps(normalized_evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                 normalized_attestation, status, score,
                 str(reviewer or "").strip() or None, str(notes or "").strip() or None,
                 now, now),
            )

    def get_visual_review(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM visual_reviews WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        raw_checks = item.pop("checks_json", "{}")
        raw_frame_evidence = item.pop("frame_evidence_json", "[]")
        try:
            decoded_checks = json.loads(raw_checks or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            decoded_checks = {}
        try:
            decoded_frame_evidence = json.loads(raw_frame_evidence or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            decoded_frame_evidence = []
        item["checks"] = decoded_checks if isinstance(decoded_checks, dict) else {}
        item["frame_evidence"] = decoded_frame_evidence if isinstance(decoded_frame_evidence, list) else []
        return item

    def queue_after_visual_review(self, session_id: str, *, image_map_sha256: str,
                                 image_set_sha256: str) -> dict[str, Any]:
        """Resume only a review-paused session whose passed review matches the map."""

        now = now_seconds()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT sessions.state, visual_reviews.status, visual_reviews.image_map_sha256,
                       visual_reviews.image_set_sha256, visual_reviews.checks_json,
                       visual_reviews.frame_evidence_json, visual_reviews.attestation,
                       visual_reviews.score
                FROM sessions LEFT JOIN visual_reviews ON visual_reviews.session_id = sessions.id
                WHERE sessions.id = ?
                """,
                (session_id,),
            ).fetchone()
            if row is None:
                raise StoreError("Session does not exist.")
            if str(row["state"]) != "reviewing_images":
                raise StoreConflictError("The session is not waiting for visual review.")
            if (
                str(row["status"] or "") != "passed"
                or str(row["image_map_sha256"] or "") != str(image_map_sha256)
                or str(row["image_set_sha256"] or "") != str(image_set_sha256)
            ):
                raise StoreConflictError("The passed visual review does not match the current image bytes.")
            try:
                review_score = float(row["score"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise StoreConflictError("The passed visual review has no valid score.") from exc
            if not math.isfinite(review_score) or review_score <= 80:
                raise StoreConflictError("The passed visual review score is below the release threshold.")
            try:
                checks = json.loads(row["checks_json"] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                checks = {}
            if (
                not isinstance(checks, dict)
                or set(checks) != set(VISUAL_REVIEW_CHECK_KEYS)
                or not all(value is True for value in checks.values())
            ):
                raise StoreConflictError("The passed visual review does not contain the required checklist.")
            try:
                frame_evidence = json.loads(row["frame_evidence_json"] or "[]")
                image_rows = [dict(item) for item in conn.execute(
                    "SELECT number, image_path, sha256, width, height FROM images WHERE session_id = ? ORDER BY number",
                    (session_id,),
                ).fetchall()]
                validate_frame_evidence(frame_evidence, image_rows, require_all_true=True)
                validate_review_attestation(row["attestation"])
            except (TypeError, ValueError, json.JSONDecodeError, VisualReviewValidationError) as exc:
                raise StoreConflictError("The passed visual review does not contain complete frame-by-frame evidence.") from exc
            conn.execute(
                "UPDATE sessions SET state = 'queued', cancel_requested = 0, worker_lease = NULL, lease_expires_at = NULL, finished_at = NULL, error_code = NULL, error_message = NULL, updated_at = ? WHERE id = ?",
                (now, session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def record_usage(self, *, request_id: str, session_id: str | None, stage: str,
                     provider: str, model: str, reasoning_effort: str | None,
                     input_tokens: int | None, cached_input_tokens: int | None,
                     output_tokens: int | None, reasoning_tokens: int | None,
                     total_tokens: int | None, duration_ms: int | None,
                     ttfb_ms: int | None) -> bool:
        if not request_id:
            return False
        with self._lock, self._connect() as conn:
            result = conn.execute(
                """
                INSERT OR IGNORE INTO usage (
                    request_id, session_id, stage, provider, model, reasoning_effort,
                    input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
                    total_tokens, duration_ms, ttfb_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (request_id, session_id, stage, provider, model, reasoning_effort,
                 input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
                 total_tokens, duration_ms, ttfb_ms, now_seconds()),
            )
        return result.rowcount > 0

    def usage_summary(self, session_id: str | None = None) -> dict[str, int]:
        where = " WHERE session_id = ?" if session_id else ""
        params = (session_id,) if session_id else ()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS requests, COALESCE(SUM(input_tokens),0) AS input_tokens, COALESCE(SUM(cached_input_tokens),0) AS cached_input_tokens, COALESCE(SUM(output_tokens),0) AS output_tokens, COALESCE(SUM(reasoning_tokens),0) AS reasoning_tokens, COALESCE(SUM(total_tokens),0) AS total_tokens FROM usage{where}",
                params,
            ).fetchone()
        return {key: int(row[key] or 0) if row is not None else 0 for key in ("requests", "input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens", "total_tokens")}

    def append_event(self, session_id: str, *, stage: str, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        created = now_seconds()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO events (session_id, stage, kind, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, stage, kind, _json(payload), created),
            )
            event_id = int(cursor.lastrowid)
        return {"id": event_id, "session_id": session_id, "stage": stage, "kind": kind, "payload": payload, "created_at": created}

    def events_after(self, session_id: str, after_id: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        bounded = _safe_limit(limit)
        try:
            cursor_id = max(0, int(after_id))
        except (TypeError, ValueError, OverflowError):
            cursor_id = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, session_id, stage, kind, payload_json, created_at FROM events WHERE session_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (session_id, cursor_id, bounded),
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            events.append({
                "id": int(row["id"]), "session_id": row["session_id"],
                "stage": row["stage"], "kind": row["kind"],
                "payload": _decode_json(row["payload_json"], {}), "created_at": row["created_at"],
            })
        return events

    def latest_workflow_stage(self, session_id: str) -> str | None:
        """Return the latest durable stage event for terminal-state attribution."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT stage FROM events
                WHERE session_id = ?
                  AND stage IN ('inspecting','transcribing','planning','generating_images','reviewing_images','compiling')
                ORDER BY id DESC LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        stage = str(row["stage"]) if row is not None else ""
        return stage if stage in STAGE_NAMES else None

    def session_detail(self, session_id: str) -> dict[str, Any] | None:
        session = self.get_session(session_id)
        if session is None:
            return None
        session["transcription"] = self.get_transcription(session_id)
        session["plan"] = self.get_plan(session_id)
        session["images"] = self.list_images(session_id)
        session["compilation"] = self.get_compilation(session_id)
        session["visual_review"] = self.get_visual_review(session_id)
        session["usage"] = self.usage_summary(session_id)
        if session.get("state") in {"failed", "partial", "cancelled", "cancelling"}:
            session["failure_stage"] = self.latest_workflow_stage(session_id)
        return session
