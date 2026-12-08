"""Date-matched local channel jobs backed by the existing durable pipeline."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time
import uuid
from zoneinfo import ZoneInfo

from fastapi import UploadFile

from .artifact_store import sha256_file
from .audio_ingest import probe_audio
from .compiler import probe_compiled_video
from .events import safe_event_payload
from .genre_modules import load_genre_module
from .slide_transitions import resolve_transition

LOGGER = logging.getLogger(__name__)
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
AUDIO = re.compile(r"(\d{2}-\d{2}-\d{2})_([1-9]\d*)\.mp3\Z")
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def selected_date(value=None):
    if value is None or value == "":
        return datetime.now(ZoneInfo("Asia/Calcutta")).date()
    for pattern in ("%Y-%m-%d", "%d-%m-%y"):
        try:
            return datetime.strptime(str(value), pattern).date()
        except ValueError:
            continue
    raise ValueError("Date must be YYYY-MM-DD or DD-MM-YY and a valid calendar date.")


def atomic_json(path, value):
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class YoutubeQueue:
    def __init__(self, *, settings, store, artifacts, supervisor, intake):
        self.settings, self.store, self.artifacts = settings, store, artifacts
        self.supervisor, self.intake = supervisor, intake
        self.root = settings.project_root / "youtube"
        self.root.mkdir(exist_ok=True)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.RLock()
        self._thread = None
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS youtube_jobs (
                channel TEXT NOT NULL, filename TEXT NOT NULL,
                session_id TEXT NOT NULL UNIQUE, source_sha256 TEXT NOT NULL,
                settings_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
                error TEXT, event_cursor INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, updated_at REAL NOT NULL,
                PRIMARY KEY(channel, filename))""")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.settings.database_path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def folder(self, slug):
        if not isinstance(slug, str) or len(slug) > 64 or not SLUG.fullmatch(slug) or slug in RESERVED:
            raise ValueError("Use a channel slug of lowercase letters, numbers and single hyphens (maximum 64 characters).")
        folder = self.root / slug
        if folder.resolve().parent != self.root.resolve():
            raise ValueError("Channel folders must stay inside the local youtube directory.")
        return folder

    def normalize(self, value):
        defaults = {
            "version": 1, "slug": "", "genre": "education", "language": "english",
            "reasoning_effort": self.settings.openai_reasoning_effort,
            "model": self.settings.openai_model, "custom_prompt": "", "transition": "",
            "transcription_provider_order": [], "visual_review_required": False,
        }
        if not isinstance(value, dict) or set(value) - set(defaults):
            raise ValueError("Channel settings contain unsupported fields.")
        result = defaults | value
        self.folder(result["slug"])
        result["genre"] = load_genre_module(result["genre"], self.settings.project_root).id
        if result["language"] not in {"english", "hindi"}:
            raise ValueError("Language must be english or hindi.")
        if result["reasoning_effort"] not in {"none", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("Choose a supported Luna reasoning effort, such as medium.")
        if not isinstance(result["model"], str) or not result["model"].strip():
            raise ValueError("A planner model is required.")
        if not isinstance(result["custom_prompt"], str) or len(result["custom_prompt"]) > self.settings.max_prompt_chars:
            raise ValueError("The custom prompt exceeds the application limit.")
        order = result["transcription_provider_order"]
        if not isinstance(order, list) or any(not isinstance(item, str) or not re.fullmatch(r"groq-[1-9]\d*", item) for item in order) or len(order) != len(set(order)):
            raise ValueError("Transcription order must contain distinct configured Groq provider IDs.")
        if type(result["visual_review_required"]) is not bool or result["version"] != 1:
            raise ValueError("Invalid channel settings version or visual review selection.")
        result["transition"] = resolve_transition(result["genre"], result["transition"])
        return result

    def save_channel(self, value):
        result = self.normalize(value)
        folder = self.folder(result["slug"])
        with self._lock:
            folder.mkdir(exist_ok=True)
            (folder / "videos").mkdir(exist_ok=True)
            atomic_json(folder / "settings.json", result)
        return result | {"folder": str(folder)}

    def channels(self):
        channels, errors = [], []
        for path in sorted(self.root.glob("*/settings.json")):
            try:
                value = self.normalize(json.loads(path.read_text(encoding="utf-8")))
                if path.parent.name != value["slug"]:
                    raise ValueError("Folder name and settings slug differ.")
                channels.append(value | {"folder": str(self.folder(value["slug"]))})
            except (ValueError, OSError) as exc:
                errors.append({"channel": path.parent.name, "message": str(exc)})
        return channels, errors

    def jobs(self):
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM youtube_jobs ORDER BY created_at, channel, filename").fetchall()
        result = []
        for row in rows:
            job = dict(row)
            job["settings"] = json.loads(job.pop("settings_json"))
            session = self.store.get_session(job["session_id"])
            job["session_state"] = session["state"] if session else None
            job["log_path"] = str(self.folder(job["channel"]) / Path(job["filename"]).with_suffix(".jsonl"))
            job["video_path"] = str(self.folder(job["channel"]) / "videos" / Path(job["filename"]).with_suffix(".mp4"))
            result.append(job)
        return result

    def scan(self, *, run_date=None, channel=None):
        target = selected_date(run_date)
        channels, errors = self.channels()
        if channel:
            self.folder(channel)
            channels = [item for item in channels if item["slug"] == channel]
            if not channels:
                raise ValueError("The selected channel has no valid saved settings.")
        added, existing = [], []
        for profile in channels:
            for path in sorted(self.folder(profile["slug"]).glob("*.mp3"), key=lambda p: (int(AUDIO.fullmatch(p.name)[2]) if AUDIO.fullmatch(p.name) else 0, p.name)):
                match = AUDIO.fullmatch(path.name)
                if not match:
                    continue
                try:
                    if selected_date(match[1]) != target:
                        continue
                    if path.resolve().parent != self.folder(profile["slug"]).resolve() or path.is_symlink():
                        raise ValueError("Audio must be a real file inside the channel folder.")
                    digest = sha256_file(path)
                    saved = {key: value for key, value in profile.items() if key != "folder"}
                    with self.connect() as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        row = conn.execute("SELECT * FROM youtube_jobs WHERE channel=? AND filename=?", (profile["slug"], path.name)).fetchone()
                        if row:
                            if row["source_sha256"] != digest:
                                raise ValueError("This filename was already queued with different audio. Use a new sequence number.")
                            existing.append(row["session_id"])
                            continue
                        sid = self.store.allocate_session_id()
                        now = time.time()
                        conn.execute("INSERT INTO youtube_jobs(channel,filename,session_id,source_sha256,settings_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (profile["slug"], path.name, sid, digest, json.dumps(saved), now, now))
                    added.append(sid)
                    self.log({"channel": profile["slug"], "filename": path.name, "session_id": sid}, "queue", "queued", settings=saved, source_sha256=digest)
                except (ValueError, OSError) as exc:
                    errors.append({"channel": profile["slug"], "filename": path.name, "message": str(exc)})
        self._wake.set()
        return {"date": target.isoformat(), "queued": added, "existing": existing, "errors": errors}

    def log(self, job, stage, event, **details):
        path = self.folder(job["channel"]) / Path(job["filename"]).with_suffix(".jsonl")
        row = {"timestamp": datetime.now(timezone.utc).isoformat(), "session_id": job["session_id"], "stage": stage, "event": event, **safe_event_payload(details)}
        with self._lock, path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def update(self, job, **values):
        allowed = {"status", "error", "event_cursor"}
        if not values or set(values) - allowed:
            raise ValueError("Invalid queue update.")
        values["updated_at"] = time.time()
        with self.connect() as conn:
            conn.execute(f"UPDATE youtube_jobs SET {','.join(key + '=?' for key in values)} WHERE session_id=?", [*values.values(), job["session_id"]])

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="audio2video-youtube-queue", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self):
        while not self._stop.is_set():
            try:
                for job in self.jobs():
                    if self._stop.is_set():
                        return
                    self.process(job)
            except Exception:
                LOGGER.exception("youtube_queue_cycle_failed")
            self._wake.wait(2)
            self._wake.clear()

    def process(self, job):
        sid = job["session_id"]
        try:
            session = self.store.get_session(sid)
            if not session and job["status"] == "queued":
                path = self.folder(job["channel"]) / job["filename"]
                if sha256_file(path) != job["source_sha256"]:
                    raise ValueError("Queued source audio changed before admission.")
                self.log(job, "admission", "started")
                with path.open("rb") as handle:
                    asyncio.run(self.intake(audio=UploadFile(file=handle, filename=path.name),
                        reserved_session_id=sid, reserved_source_sha256=job["source_sha256"], **job["settings"]))
                session = self.store.get_session(sid)
                if session is None:
                    raise RuntimeError("Session intake returned without a durable session.")
                if session["source_sha256"] != job["source_sha256"]:
                    self.supervisor.cancel(sid)
                    raise ValueError("Audio changed during intake; session cancelled.")
                self.update(job, status="session", error=None)
            if not session:
                return
            cursor = job["event_cursor"]
            while True:
                events = self.store.events_after(sid, cursor, 100)
                for event in events:
                    self.log(job, event["stage"], event["kind"], source_timestamp=datetime.fromtimestamp(event["created_at"], timezone.utc).isoformat(), event_id=event["id"], details=event["payload"])
                    cursor = event["id"]
                if len(events) < 100:
                    break
            if cursor != job["event_cursor"]:
                self.update(job, event_cursor=cursor)
            if session["state"] in {"failed", "partial", "cancelled"}:
                message = f"{session.get('error_code') or session['state']}: {session.get('error_message') or ''}"
                if job["error"] != message:
                    self.log(job, "pipeline", session["state"], message=message)
                    self.update(job, status="blocked", error=message)
            elif session["state"] == "completed" and job["status"] not in {"completed", "blocked"}:
                self.deliver(job, session)
        except Exception as exc:
            # Isolate one audio's failure, retain its durable row and all session artifacts.
            detail = getattr(exc, "detail", None)
            message = json.dumps(detail) if detail else str(exc)
            self.log(job, "queue", "blocked", error_type=type(exc).__name__, message=message)
            self.update(job, status="blocked", error=message[:1000])
            LOGGER.exception("youtube_job_blocked session=%s", sid)

    def deliver(self, job, session):
        sid = job["session_id"]
        compilation = self.store.get_compilation(sid)
        if not compilation or compilation.get("status") != "complete":
            raise ValueError("Completed session has no committed compilation.")
        self.artifacts.verify(sid, compilation["output_path"], compilation["sha256"])
        source = self.artifacts.resolve_path(sid, compilation["output_path"])
        digest = sha256_file(source)
        if digest != compilation["sha256"]:
            raise ValueError("Compiled video no longer matches its committed SHA-256.")
        self.artifacts.verify(sid, session["source_path"], session["source_sha256"])
        audio = self.artifacts.resolve_path(sid, session["source_path"])
        source_facts = probe_audio(audio, timeout_seconds=60.0,
                                   max_duration_seconds=self.settings.max_audio_duration_seconds)
        facts = probe_compiled_video(source, expected_duration=float(source_facts["duration_seconds"]))
        destination = self.folder(job["channel"]) / "videos" / Path(job["filename"]).with_suffix(".mp4")
        destination.parent.mkdir(exist_ok=True)
        temporary = destination.with_suffix(".mp4.partial")
        if destination.exists() and sha256_file(destination) != digest:
            raise ValueError("A different video already exists at the delivery path; it was not overwritten.")
        if not destination.exists():
            try:
                shutil.copyfile(source, temporary)
                if sha256_file(temporary) != digest:
                    raise ValueError("Video delivery copy failed SHA-256 verification.")
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        self.log(job, "delivery", "completed", video=str(destination), sha256=digest, facts=facts)
        self.update(job, status="completed", error=None)

    def retry(self, sid):
        with self._lock:
            job = next((item for item in self.jobs() if item["session_id"] == sid), None)
            if not job:
                raise ValueError("Channel job does not exist.")
            if job["status"] != "blocked":
                raise ValueError("Only a blocked channel job can be retried.")
            session = self.store.get_session(sid)
            if session and session["state"] in {"failed", "partial"}:
                self.supervisor.retry(sid)
            elif session and session["state"] == "cancelled":
                raise ValueError("Cancelled sessions are not retried by the channel queue.")
            self.log(job, "queue", "retry_requested")
            self.update(job, status="session" if session else "queued", error=None)
            self._wake.set()
        return {"session_id": sid, "status": "queued"}
