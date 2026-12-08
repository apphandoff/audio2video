from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
import subprocess
import sqlite3
from contextlib import closing

from backend.artifact_store import ArtifactStore
from backend.audio_store import AudioStore, StoreError, VISUAL_REVIEW_CHECK_KEYS
from backend.openai_integration import RESPONSES_IMAGE_GENERATION_ROUTE
from backend.config import Settings
from backend.image_generation_service import ImageGenerationService
from backend.jobs import PipelineSupervisor
from backend.events import EventRecorder
from backend.openai_integration import OpenAIResponsesImageGenerator
from backend.source_identity import get_source_identity, source_tree_sha256
from backend.visual_review_contract import (
    VisualReviewValidationError,
    validate_frame_evidence,
    validate_review_attestation,
)


def _checks(value: bool = True) -> dict[str, bool]:
    return {key: value for key in VISUAL_REVIEW_CHECK_KEYS}


def _evidence(digest: str = "a" * 64, checks: dict[str, bool] | None = None) -> list[dict[str, object]]:
    return [{
        "number": 1,
        "image_sha256": digest,
        "checks": checks or _checks(),
        "notes": "The frame was inspected at full size against the visual contract.",
    }]


class VisualReviewBoundaryTests(unittest.TestCase):
    def test_review_selection_survives_restart_and_retry(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-review-selection-") as name:
            path = Path(name) / "state.sqlite3"
            store = AudioStore(path)
            for session_id, required in (("ABCD1234", False), ("EFGH5678", True)):
                store.create_session(
                    session_id=session_id, source_filename="voice.wav", source_path="input.wav",
                    source_sha256="c" * 64, custom_prompt="", model="gpt-6-luna",
                    reasoning_effort="low", visual_review_required=required,
                )
                reopened = AudioStore(path)
                self.assertIs(reopened.get_session(session_id)["visual_review_required"], required)
                reopened.set_error(session_id, code="test_failure", message="unit-test retry")
                self.assertIs(reopened.reset_for_retry(session_id)["visual_review_required"], required)

    def test_legacy_sessions_keep_review_enabled_after_schema_migration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-review-migration-") as name:
            path = Path(name) / "state.sqlite3"
            store = AudioStore(path)
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="c" * 64, custom_prompt="", model="gpt-6-luna", reasoning_effort="low",
            )
            with closing(sqlite3.connect(path)) as conn:
                conn.execute("ALTER TABLE sessions DROP COLUMN visual_review_required")
                conn.execute("PRAGMA user_version = 10")
                conn.commit()
            migrated = AudioStore(path)
            self.assertIs(migrated.get_session("ABCD1234")["visual_review_required"], True)
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 12)

    def test_new_sessions_default_to_automatic_compilation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-review-default-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            session = store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="c" * 64, custom_prompt="", model="gpt-6-luna", reasoning_effort="low",
            )
            self.assertIs(session["visual_review_required"], False)

    def test_pipeline_pauses_only_for_selected_review_without_fabricating_approval(self) -> None:
        for required in (False, True):
            with self.subTest(required=required), tempfile.TemporaryDirectory(prefix="a2v-review-gate-") as name:
                root = Path(name)
                store = AudioStore(root / "state.sqlite3")
                artifacts = ArtifactStore(root / "output")
                artifacts.create_session("ABCD1234")
                store.create_session(
                    session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                    source_sha256="c" * 64, custom_prompt="", model="gpt-6-luna",
                    reasoning_effort="low", visual_review_required=required,
                )
                session = store.transition("ABCD1234", "generating_images", allow_recovery=True)
                supervisor = PipelineSupervisor(
                    settings=Settings.from_environment(root), store=store, artifacts=artifacts,
                    events=EventRecorder(store, artifacts),
                )
                try:
                    ready = supervisor._prepare_visual_review(
                        session=session, image_map_hash="e" * 64, image_set_hash="f" * 64,
                        images=[{"number": 1}], lease_id="test-lease", attempt=1,
                    )
                    self.assertEqual(ready, not required)
                    if required:
                        self.assertEqual(store.get_session("ABCD1234")["state"], "reviewing_images")
                        self.assertEqual(store.get_visual_review("ABCD1234")["status"], "pending")
                    else:
                        self.assertIsNone(store.get_visual_review("ABCD1234"))
                        store.transition("ABCD1234", "compiling")
                        self.assertEqual(store.get_session("ABCD1234")["state"], "compiling")
                    kinds = [event["kind"] for event in store.events_after("ABCD1234", 0)]
                    self.assertIn("visual_review_required" if required else "visual_review_skipped", kinds)
                    self.assertNotIn("visual_review_passed", kinds)
                finally:
                    supervisor.stop()

    def test_frame_evidence_is_exactly_bound_to_current_image_bytes(self) -> None:
        current = [{"number": 1, "image_path": "images/001.png", "sha256": "a" * 64, "width": 1536, "height": 864}]
        normalized = validate_frame_evidence(_evidence(), current, require_all_true=True)
        self.assertEqual(normalized[0]["image_sha256"], "a" * 64)

        with self.assertRaises(VisualReviewValidationError):
            validate_frame_evidence(_evidence("b" * 64), current, require_all_true=True)
        with self.assertRaises(VisualReviewValidationError):
            validate_frame_evidence(_evidence(checks=_checks(False)), current, require_all_true=True)
        with self.assertRaises(VisualReviewValidationError):
            validate_frame_evidence([], current, require_all_true=True)

    def test_store_will_not_queue_a_passed_review_without_frame_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-review-test-") as name:
            root = Path(name)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234",
                source_filename="voice.wav",
                source_path="input.wav",
                source_sha256="c" * 64,
                custom_prompt="",
                model="gpt-6-luna",
                reasoning_effort="low",
                transcription_language="english",
            )
            store.seed_images(
                "ABCD1234",
                [{
                    "number": 1,
                    "start_seconds": 0,
                    "end_seconds": 1,
                    "topic": "topic",
                    "image_prompt": "A documentary frame",
                    "negative_prompt": "questions",
                    "source_segment_ids": [0],
                    "template": "split_teach",
                }],
                plan_hash="d" * 64,
                model="gpt-image-2.5-sunburst",
                attempt=1,
            )
            store.set_image_status(
                "ABCD1234", 1, status="complete", attempts=1,
                sha256="a" * 64, width=1536, height=864,
                provider_model="gpt-image-2.5-sunburst",
                provider_route=RESPONSES_IMAGE_GENERATION_ROUTE,
            )
            store.transition("ABCD1234", "reviewing_images", allow_recovery=True)
            with self.assertRaises(StoreError):
                store.upsert_visual_review(
                    "ABCD1234", image_map_sha256="e" * 64,
                    image_set_sha256="f" * 64, status="passed", score=92,
                    reviewer="reviewer", notes="The whole set was checked.",
                    checks=_checks(),
                )

            evidence = _evidence()
            store.upsert_visual_review(
                "ABCD1234", image_map_sha256="e" * 64,
                image_set_sha256="f" * 64, status="passed", score=92,
                reviewer="reviewer", notes="The whole set was checked.",
                checks=_checks(), frame_evidence=evidence,
                attestation="I inspected every committed frame and approve this exact image set.",
            )
            review = store.get_visual_review("ABCD1234")
            self.assertEqual(review["frame_evidence"], evidence)
            self.assertTrue(review["attestation"])
            queued = store.queue_after_visual_review(
                "ABCD1234", image_map_sha256="e" * 64, image_set_sha256="f" * 64,
            )
            self.assertEqual(queued["state"], "queued")

    def test_attestation_cannot_be_empty(self) -> None:
        with self.assertRaises(VisualReviewValidationError):
            validate_review_attestation("too short")

    def test_store_rejects_a_passing_score_at_or_below_the_threshold(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-review-score-") as name:
            root = Path(name)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="c" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
            )
            store.seed_images(
                "ABCD1234", [{
                    "number": 1, "start_seconds": 0, "end_seconds": 1,
                    "topic": "topic", "image_prompt": "A documentary frame",
                    "negative_prompt": "questions", "source_segment_ids": [0],
                    "template": "split_teach",
                }], plan_hash="d" * 64, model="gpt-image-2.5-sunburst", attempt=1,
            )
            store.set_image_status(
                "ABCD1234", 1, status="complete", attempts=1, sha256="a" * 64,
                width=1536, height=864, provider_model="gpt-image-2.5-sunburst",
                provider_route=RESPONSES_IMAGE_GENERATION_ROUTE,
            )
            store.transition("ABCD1234", "reviewing_images", allow_recovery=True)
            evidence = _evidence()
            with self.assertRaises(StoreError):
                store.upsert_visual_review(
                    "ABCD1234", image_map_sha256="e" * 64, image_set_sha256="f" * 64,
                    status="passed", score=80, reviewer="reviewer",
                    notes="The whole set was checked.", checks=_checks(),
                    frame_evidence=evidence,
                    attestation="I inspected every committed frame and approve this exact image set.",
                )

    def test_source_identity_excludes_environment_secrets_and_detects_dirty_source(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-source-id-") as name:
            root = Path(name)
            (root / "backend").mkdir()
            (root / "dashboard" / "src").mkdir(parents=True)
            (root / ".gitignore").write_text(".env\n", encoding="utf-8")
            (root / ".env").write_text("GROQ_API_KEY1=do-not-hash\n", encoding="utf-8")
            (root / "backend" / "example.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "dashboard" / "src" / "example.js").write_text("export const value = 1;\n", encoding="utf-8")
            subprocess.run(["git", "init", "--quiet"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "add", ".gitignore", "backend", "dashboard"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "-c", "user.name=Audio2Video Tests", "-c", "user.email=tests@example.invalid", "commit", "--quiet", "-m", "source identity fixture"],
                cwd=root, check=True, capture_output=True,
            )
            clean = get_source_identity(root)
            self.assertEqual(clean["status"], "clean")
            self.assertTrue(clean["release_eligible"])
            original_digest = source_tree_sha256(root)
            (root / "backend" / "example.py").write_text("VALUE = 2\n", encoding="utf-8")
            dirty = get_source_identity(root)
            self.assertEqual(dirty["status"], "dirty")
            self.assertFalse(dirty["release_eligible"])
            self.assertNotEqual(original_digest, dirty["tree_sha256"])

    def test_image_service_defaults_to_the_active_responses_image_route(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-provider-route-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            service = ImageGenerationService(settings=settings, artifacts=ArtifactStore(root / "output"))
            provider_owner = getattr(service.provider, "__self__", None)
            self.assertIsInstance(provider_owner, OpenAIResponsesImageGenerator)


if __name__ == "__main__":
    unittest.main()
