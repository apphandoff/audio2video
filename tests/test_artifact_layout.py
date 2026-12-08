import tempfile
import unittest
from pathlib import Path

from backend.artifact_store import ArtifactStore, ArtifactPathError, ArtifactValidationError, sha256_file
from backend.session_intake import prepare_session_directory


class ArtifactLayoutTests(unittest.TestCase):
    def test_new_sessions_group_internal_files_but_keep_stable_ids(self):
        with tempfile.TemporaryDirectory() as root:
            store = ArtifactStore(root)
            directory = store.create_session("ABCD1234")
            for logical, physical in {
                "transcript.json": "metadata/transcript.json",
                "outline.md": "metadata/outline.md",
                "claim-responses/one.json": "diagnostics/claim-responses/one.json",
                "transcription-responses/one.json": "diagnostics/transcription-responses/one.json",
                "plan-response-attempt-1-0.json": "diagnostics/plan-response-attempt-1-0.json",
                "planning-history/attempt-1/plan.md": "diagnostics/planning-history/attempt-1/plan.md",
                "manifest.json": "manifest.json", "plan.md": "plan.md",
                "images/001.png": "images/001.png", "video.mp4": "video.mp4",
            }.items():
                with self.subTest(logical=logical):
                    result = store.write_bytes("ABCD1234", logical, b"committed bytes")
                    self.assertEqual(result["path"], logical)
                    self.assertTrue((directory / physical).is_file())
                    self.assertEqual(store.read_bytes("ABCD1234", logical), b"committed bytes")
            store.append_jsonl("ABCD1234", "events.jsonl", {"event": "committed"})
            self.assertTrue((directory / "logs/events.jsonl").is_file())

    def test_migration_and_restart_preserve_original_bytes_and_hashes(self):
        with tempfile.TemporaryDirectory() as root:
            store = ArtifactStore(root)
            directory = store.create_session("ABCD1234")
            (directory / "claim-responses").mkdir()
            originals = {"transcript.json": b'{"segments":[]}',
                         "claim-responses/one.json": b'{"source":"real response"}',
                         "input.mp3": b"source audio", "events.jsonl": b'{"event":1}\n'}
            for name, data in originals.items():
                (directory / name).write_bytes(data)
            hashes = {name: sha256_file(directory / name) for name in originals}
            self.assertEqual(store.read_json("ABCD1234", "transcript.json"), {"segments": []})
            self.assertEqual(len(store.reorganize_session("ABCD1234")), 3)
            restarted = ArtifactStore(root)
            for name, digest in hashes.items():
                self.assertEqual(restarted.verify("ABCD1234", name, digest)["sha256"], digest)
                self.assertEqual(restarted.read_bytes("ABCD1234", name), originals[name])
            self.assertEqual(restarted.reorganize_session("ABCD1234"), [])
            self.assertFalse((directory / "claim-responses").exists())

    def test_conflict_rejects_before_moving_anything(self):
        with tempfile.TemporaryDirectory() as root:
            store = ArtifactStore(root)
            directory = store.create_session("ABCD1234")
            (directory / "metadata").mkdir()
            (directory / "transcript.json").write_bytes(b"original")
            (directory / "metadata/transcript.json").write_bytes(b"different")
            with self.assertRaises(ArtifactValidationError):
                store.reorganize_session("ABCD1234")
            self.assertEqual((directory / "transcript.json").read_bytes(), b"original")
            with self.assertRaises(ArtifactValidationError):
                store.resolve_path("ABCD1234", "transcript.json")

    def test_paths_remain_inside_session(self):
        with tempfile.TemporaryDirectory() as root:
            store = ArtifactStore(root)
            for name in (".", "", "../escape.json", "C:/escape.json", "/escape.json", "metadata/../../escape.json"):
                with self.subTest(name=name), self.assertRaises(ArtifactPathError):
                    store.resolve_path("ABCD1234", name)

    def test_reserved_intake_is_idempotent_after_structuring(self):
        with tempfile.TemporaryDirectory() as root:
            store = ArtifactStore(root)
            for _ in range(2):
                prepare_session_directory(store, "ABCD1234", reserved_source_sha256="a" * 64)
            self.assertTrue((store.session_dir("ABCD1234") / "metadata/intake-reservation.json").is_file())


if __name__ == "__main__":
    unittest.main()
