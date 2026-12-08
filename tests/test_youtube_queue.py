from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from backend.config import get_settings
from backend.artifact_store import ArtifactStore
from backend.audio_store import AudioStore
from backend.youtube_queue import YoutubeQueue, selected_date
from backend.artifact_store import sha256_file
from backend.session_intake import prepare_session_directory


class YoutubeQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="a2v-youtube-")
        root = Path(self.temp.name)
        base = get_settings()
        shutil.copytree(base.project_root / "modules", root / "modules")
        self.settings = replace(base, project_root=root, database_path=root / "state.db", output_dir=root / "output")
        self.store = AudioStore(self.settings.database_path)
        self.artifacts = ArtifactStore(self.settings.output_dir)
        self.queue = self.reopen()
        self.queue.save_channel({"slug": "test-channel", "genre": "stick-figure", "language": "english", "reasoning_effort": "medium"})
        self.folder = root / "youtube" / "test-channel"

    def tearDown(self):
        self.temp.cleanup()

    def reopen(self):
        return YoutubeQueue(settings=self.settings, store=self.store, artifacts=self.artifacts, supervisor=None, intake=None)

    def test_default_run_resolves_today_in_calcutta_without_date_override(self):
        expected = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
        self.assertEqual(selected_date(), expected)
        self.assertEqual(selected_date(""), expected)
        result = self.queue.scan()
        self.assertEqual(result["date"], expected.isoformat())
        self.assertEqual(result["queued"], [])
        self.assertEqual(result["errors"], [])

    def test_saved_complete_settings_and_date_sequence_matching(self):
        profile = json.loads((self.folder / "settings.json").read_text())
        self.assertEqual(profile["model"], self.settings.openai_model)
        self.assertFalse(profile["visual_review_required"])
        for name in ("07-10-26_1.mp3", "07-10-26_2.mp3", "08-10-26_1.mp3", "not-a-date.mp3", "07-10-26_0.mp3"):
            (self.folder / name).write_bytes(b"isolated intake selection fixture")
        result = self.queue.scan(run_date="2026-10-07")
        self.assertEqual(len(result["queued"]), 2)
        self.assertEqual([job["filename"] for job in self.queue.jobs()], ["07-10-26_1.mp3", "07-10-26_2.mp3"])
        self.assertEqual(self.queue.jobs()[0]["settings"]["genre"], "stick-figure")
        log = json.loads((self.folder / "07-10-26_1.jsonl").read_text().splitlines()[0])
        self.assertIn("+00:00", log["timestamp"])
        self.assertEqual(log["event"], "queued")

    def test_concurrent_scans_restart_and_immutable_snapshot(self):
        (self.folder / "07-10-26_1.mp3").write_bytes(b"isolated selection fixture")
        other = self.reopen()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda queue: queue.scan(run_date="07-10-26"), (self.queue, other)))
        self.assertEqual(sum(len(item["queued"]) for item in results), 1)
        original = self.queue.jobs()[0]
        self.queue.save_channel({"slug": "test-channel", "genre": "education", "language": "hindi", "reasoning_effort": "high"})
        restarted = self.reopen()
        self.assertEqual(restarted.jobs()[0]["settings"]["genre"], "stick-figure")
        self.assertEqual(restarted.scan(run_date="07-10-26")["existing"], [original["session_id"]])

    def test_changed_source_is_rejected_without_losing_job(self):
        source = self.folder / "07-10-26_1.mp3"
        source.write_bytes(b"first")
        sid = self.queue.scan(run_date="07-10-26")["queued"][0]
        source.write_bytes(b"second")
        result = self.queue.scan(run_date="07-10-26")
        self.assertFalse(result["queued"])
        self.assertIn("different audio", result["errors"][0]["message"])
        self.assertEqual(self.queue.jobs()[0]["session_id"], sid)

    def test_bad_profile_is_isolated_and_paths_are_validated(self):
        bad = self.settings.project_root / "youtube" / "bad"
        bad.mkdir()
        (bad / "settings.json").write_text("broken json")
        (self.folder / "07-10-26_1.mp3").write_bytes(b"fixture")
        result = self.queue.scan(run_date="07-10-26")
        self.assertEqual(len(result["queued"]), 1)
        self.assertEqual(result["errors"][0]["channel"], "bad")
        for slug in ("../escape", "CON", "con", "a/b", "-bad", "bad--slug"):
            with self.assertRaises(ValueError):
                self.queue.save_channel({"slug": slug})
        with self.assertRaises(ValueError):
            selected_date("31-02-26")

    def test_admission_failure_has_timestamped_log_and_durable_retry(self):
        (self.folder / "07-10-26_1.mp3").write_bytes(b"fixture")
        sid = self.queue.scan(run_date="07-10-26")["queued"][0]
        async def unavailable(**options):
            raise ValueError("precise isolated admission failure")
        self.queue.intake = unavailable
        self.queue.process(self.queue.jobs()[0])
        reopened = self.reopen()
        self.assertEqual(reopened.jobs()[0]["status"], "blocked")
        self.assertIn("precise isolated admission failure", reopened.jobs()[0]["error"])
        reopened.retry(sid)
        self.assertEqual(reopened.jobs()[0]["status"], "queued")

    def test_real_ffmpeg_delivery_and_restart_do_not_replace_video(self):
        source_audio = self.folder / "07-10-26_1.mp3"
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "libmp3lame", str(source_audio)], check=True, timeout=30)
        sid = self.queue.scan(run_date="07-10-26")["queued"][0]
        self.artifacts.create_session(sid)
        self.store.create_session(session_id=sid, source_filename="07-10-26_1.mp3", source_path="input.mp3", source_sha256=self.queue.jobs()[0]["source_sha256"], custom_prompt="", model=self.settings.openai_model, reasoning_effort="medium", genre="stick-figure", transcription_language="english")
        shutil.copyfile(source_audio, self.artifacts.session_dir(sid) / "input.mp3")
        video = self.artifacts.session_dir(sid) / "video.mp4"
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=1536x864:r=30:d=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "1", str(video)], check=True, timeout=30)
        digest = sha256_file(video)
        self.store.upsert_compilation(sid, image_map_sha256="fixture", command_fingerprint="real-ffmpeg", output_path="video.mp4", status="complete", attempt=1, sha256=digest)
        job = self.queue.jobs()[0]
        session = self.store.get_session(sid)
        self.assertNotIn("duration_seconds", session)
        self.queue.deliver(job, session)
        destination = self.folder / "videos" / "07-10-26_1.mp4"
        self.assertEqual(sha256_file(destination), digest)
        timestamp = destination.stat().st_mtime_ns
        restarted = self.reopen()
        self.assertEqual(restarted.jobs()[0]["status"], "completed")
        restarted.deliver(restarted.jobs()[0], session)
        self.assertEqual(destination.stat().st_mtime_ns, timestamp)
        destination.write_bytes(b"unexpected existing video")
        with self.assertRaisesRegex(ValueError, "not overwritten"):
            restarted.deliver(restarted.jobs()[0], session)
        self.assertEqual(destination.read_bytes(), b"unexpected existing video")

    def test_interrupted_intake_reuses_only_its_own_reserved_artifacts(self):
        sid = "TEST1234"
        self.artifacts.create_session(sid)
        prepare_session_directory(self.artifacts, sid, reserved_source_sha256="source-hash")
        self.artifacts.write_bytes(sid, "input.mp3", b"already copied source")
        prepare_session_directory(self.artifacts, sid, reserved_source_sha256="source-hash")
        self.assertEqual(self.artifacts.read_bytes(sid, "input.mp3"), b"already copied source")
        with self.assertRaisesRegex(Exception, "different source"):
            prepare_session_directory(self.artifacts, sid, reserved_source_sha256="other-hash")
        self.artifacts.create_session("TEST5678")
        self.artifacts.write_text("TEST5678", "do-not-touch.txt", "user artifact")
        with self.assertRaisesRegex(Exception, "not overwritten"):
            prepare_session_directory(self.artifacts, "TEST5678", reserved_source_sha256="source-hash")
        self.assertEqual(self.artifacts.read_bytes("TEST5678", "do-not-touch.txt"), b"user artifact")


if __name__ == "__main__":
    unittest.main()
