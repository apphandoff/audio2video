from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path
import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from PIL import Image

from backend.artifact_store import ArtifactPathError, ArtifactStore, ArtifactValidationError
from backend.audio_store import AudioStore
from backend.compiler import compile_session, _transition_arguments
from backend.config import Settings
from backend.env_utils import configure_local_ffmpeg
from backend.events import EventRecorder
from backend.image_generation_service import ImageGenerationError, ImageGenerationService, ImageRateLimited, image_capability
from backend.jobs import PipelineSupervisor, _word_timing_exceeds_frame_cadence
from backend.planning_service import PLANNER_CONTRACT_VERSION
from backend.openai_integration import (
    CODEX_IMAGE_PROVIDER_MODEL,
    CodexAppServerImageGenerator,
    GPT_IMAGE_MODEL,
    OpenAICancelled,
    OpenAIImageQuotaExceeded,
    OpenAIProtocolError,
    RESPONSES_IMAGE_GENERATION_ROUTE,
)
from backend.render_contract import BASE_NAVY_RGB, CANVAS, IMAGE_GENERATION_SIZE, negative_prompt_for_template, select_concept_palette, split_teach_visual_direction
from backend.schemas import (
    ClaimExtractionValidationError,
    OutlineValidationError,
    PlanValidationError,
    _has_misleading_gas_metaphor,
    _normalise_bullet_icon_concepts,
    _normalise_embedded_artifact,
    _normalise_annotations,
    _normalise_split_scene_subject,
    _repair_required_artifact_input,
    _neutralise_gas_literal_language,
    _missing_measurement_values,
    _measurement_values,
    _requires_hero_annotation,
    _normalise_description,
    _normalise_declarative_heading,
    _is_question_like,
    _validate_visible_language,
    _validate_physical_visual_brief,
    compose_image_prompt,
    validate_outline,
    validate_claim_extraction,
    validate_claim_extraction_partial,
    validate_plan,
)
from backend.session_contract import inspect_session_contract


class WordTimestampCadenceTests(unittest.TestCase):
    def test_word_spans_that_make_frames_impossible_are_rejected_for_reuse(self) -> None:
        transcript = {
            "segments": [
                {"id": 35, "words": [{"word": "इ", "start": 215.3, "end": 226.28}]},
                {"id": 60, "words": [{"word": "शिव", "start": 425.64, "end": 440.0}]},
                {"id": 1, "words": [{"word": "ठीक", "start": 0.0, "end": 1.0}]},
            ],
        }

        issues = _word_timing_exceeds_frame_cadence(transcript, 10.0)

        self.assertEqual([issue["segment_id"] for issue in issues], [35, 60])
        self.assertEqual([issue["duration_seconds"] for issue in issues], [10.98, 14.36])
        self.assertEqual(_word_timing_exceeds_frame_cadence(transcript, None), [])


class PipelineRetryPolicyTests(unittest.TestCase):
    def test_provider_limit_retry_preserves_completed_transcription(self) -> None:
        for code in ("quota_exhausted", "rate_limited", "cinematic_lock_failed", "claim_extraction_failed", "future_planning_failure"):
            with self.subTest(code=code):
                supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
                supervisor.store = MagicMock()
                supervisor.store.get_session.return_value = {"error_code": code}
                supervisor.store.get_transcription.return_value = {
                    "status": "complete", "artifact_sha256": "a" * 64,
                }
                supervisor.store.reset_for_retry.return_value = {"attempt": 9}
                supervisor.events = MagicMock()
                supervisor.enqueue = MagicMock()
                supervisor.retry("HYUS0335")
                supervisor.store.reset_for_retry.assert_called_once_with(
                    "HYUS0335", preserve_transcript=True,
                )
                supervisor.events.emit.assert_called_once_with(
                    "HYUS0335", stage="pipeline", kind="retry_requested",
                    attempt=9, resume_stage="planning",
                )

    def test_plan_validation_failure_retries_from_planning_with_transcript_preserved(self) -> None:
        supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
        supervisor.store = MagicMock()
        supervisor.store.get_session.return_value = {"error_code": "plan_invalid"}
        supervisor.store.get_transcription.return_value = {"status": "complete", "artifact_sha256": "a" * 64}
        queued = {"id": "IEBE3688", "attempt": 7, "state": "queued"}
        supervisor.store.reset_for_retry.return_value = queued
        supervisor.events = MagicMock()
        supervisor.enqueue = MagicMock(return_value=True)

        retried = supervisor.retry("IEBE3688")

        self.assertEqual(retried, queued)
        supervisor.store.reset_for_retry.assert_called_once_with(
            "IEBE3688", preserve_transcript=True,
        )
        supervisor.events.emit.assert_called_once_with(
            "IEBE3688", stage="pipeline", kind="retry_requested",
            attempt=7, resume_stage="planning",
        )
        supervisor.enqueue.assert_called_once_with("IEBE3688")

    def test_cancelled_planning_retry_preserves_only_a_completed_transcript(self) -> None:
        supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
        supervisor.store = MagicMock()
        supervisor.store.get_session.return_value = {"error_code": "cancelled"}
        supervisor.store.get_transcription.return_value = {
            "status": "complete", "artifact_sha256": "b" * 64,
        }
        queued = {"id": "IEBE3688", "attempt": 9, "state": "queued"}
        supervisor.store.reset_for_retry.return_value = queued
        supervisor.events = MagicMock()
        supervisor.enqueue = MagicMock(return_value=True)

        supervisor.retry("IEBE3688")

        supervisor.store.reset_for_retry.assert_called_once_with(
            "IEBE3688", preserve_transcript=True,
        )
        supervisor.events.emit.assert_called_once_with(
            "IEBE3688", stage="pipeline", kind="retry_requested",
            attempt=9, resume_stage="planning",
        )

    def test_planner_network_timeout_retries_from_cached_transcript(self) -> None:
        supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
        supervisor.store = MagicMock()
        supervisor.store.get_session.return_value = {"error_code": "network_error"}
        supervisor.store.get_transcription.return_value = {
            "status": "complete", "artifact_sha256": "c" * 64,
        }
        queued = {"id": "IEBE3688", "attempt": 20, "state": "queued"}
        supervisor.store.reset_for_retry.return_value = queued
        supervisor.events = MagicMock()
        supervisor.enqueue = MagicMock(return_value=True)

        retried = supervisor.retry("IEBE3688")

        self.assertEqual(retried, queued)
        supervisor.store.reset_for_retry.assert_called_once_with(
            "IEBE3688", preserve_transcript=True,
        )
        supervisor.events.emit.assert_called_once_with(
            "IEBE3688", stage="pipeline", kind="retry_requested",
            attempt=20, resume_stage="planning",
        )
        supervisor.enqueue.assert_called_once_with("IEBE3688")


class FakeImageAppServer:
    def __init__(self, notifications=None, *, on_notification=None):
        self.notifications = list(notifications or [])
        self.on_notification = on_notification
        self.interrupts = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def thread_start(self, **_kwargs):
        return {"thread": {"id": "thread-1"}}

    def turn_start(self, **_kwargs):
        return {"turn": {"id": "turn-1"}}

    def next_notification(self, **_kwargs):
        if self.on_notification is not None:
            self.on_notification(self)
        if self.notifications:
            return self.notifications.pop(0)
        return None

    def turn_interrupt(self, **kwargs):
        self.interrupts.append(kwargs)
        return {}


class Audio2VideoContractsTest(unittest.TestCase):
    def test_verified_images_do_not_require_generation_quota(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(session_id="ABCD1234", source_filename="input.m4a",
                                 source_path="input.m4a", source_sha256="a" * 64,
                                 custom_prompt="", model="gpt-6-luna", reasoning_effort="high")
            slide = {"number": 1, "topic": "Source beat", "start_seconds": 0, "end_seconds": 5,
                     "image_prompt": "Source-bound frame", "source_segment_ids": [0]}
            store.seed_images("ABCD1234", [slide], plan_hash="b" * 64,
                              model=GPT_IMAGE_MODEL, attempt=1)
            data = BytesIO()
            Image.new("RGB", (1536, 864), "blue").save(data, format="PNG")
            artifact = artifacts.write_bytes("ABCD1234", "images/001.png", data.getvalue())
            store.set_image_status("ABCD1234", 1, status="complete", sha256=artifact["sha256"],
                                   width=1536, height=864)
            supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
            supervisor.store, supervisor.artifacts = store, artifacts
            supervisor.settings = MagicMock(image_workers=1)
            supervisor.events = EventRecorder(store, artifacts)
            supervisor.image_service = MagicMock()
            supervisor.image_service.preflight.side_effect = AssertionError("No generation admission is needed")
            supervisor._transition = MagicMock()
            supervisor._check_cancel = MagicMock()
            supervisor._finalize_image_map = MagicMock(return_value=({"finalized": True}, "hash"))
            result = supervisor._ensure_images(session_id="ABCD1234", image_map={"slides": [slide]},
                                               plan_hash="b" * 64, attempt=1, lease_id=None,
                                               cancel_event=threading.Event())
            self.assertEqual(result, ({"finalized": True}, "hash"))
            supervisor.image_service.preflight.assert_not_called()
            supervisor.image_service.generate.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows CreateProcess regression")
    def test_237_frame_transition_command_avoids_windows_launch_limit(self) -> None:
        from backend.slide_transitions import ffmpeg_transition_graph
        ffmpeg = shutil.which("ffmpeg")
        self.assertIsNotNone(ffmpeg)
        slides = [{"start_seconds": index * 5.0, "end_seconds": (index + 1) * 5.0}
                  for index in range(237)]
        durations, graph, pad = ffmpeg_transition_graph(slides, "dissolve")
        root = Path.cwd() / "output" / "QSFQ9780"
        paths = [root / "images" / f"{index + 1:03}.png" for index in range(237)]
        old = [ffmpeg, "-version"]
        for path, duration in zip(paths, durations):
            old.extend(["-loop", "1", "-framerate", "30", "-t", f"{duration:.6f}", "-i", str(path)])
        old.extend(["-filter_complex", graph])
        self.assertGreater(len(subprocess.list2cmdline(old)), 32767)
        with self.assertRaises(OSError) as caught:
            subprocess.run(old, capture_output=True, check=True)
        self.assertEqual(caught.exception.winerror, 206)
        new = [ffmpeg, "-version", *_transition_arguments(
            [path.relative_to(root) for path in paths], durations,
            ".transitions-test.txt", pad, root / "input.m4a")]
        self.assertLess(len(subprocess.list2cmdline(new)), 32767)
        self.assertEqual(new.count("-threads"), 237)
        for index, argument in enumerate(new):
            if argument == "-threads":
                self.assertEqual(new[index + 1], "1")
        # -version exits without reading media, proving CreateProcess succeeded.
        # The real compiler test separately verifies file-backed rendering.
        launched = subprocess.run(new, capture_output=True)
        self.assertEqual(launched.returncode, 0, launched.stderr.decode(errors="replace"))

    def test_plan_revision_preserves_only_unchanged_generation_inputs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-plan-revision-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            sid = "REVS0001"
            store.create_session(session_id=sid, source_filename="input.m4a", source_path="input.m4a",
                                 source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna", reasoning_effort="high")
            slides = [{"number": n, "start_seconds": n - 1, "end_seconds": n, "topic": "Beat",
                       "image_prompt": f"Original beat {n}", "generation_context_sha256": "c" * 64,
                       "source_segment_ids": [n - 1]} for n in (1, 2)]
            store.seed_images(sid, slides, plan_hash="a" * 64, model=GPT_IMAGE_MODEL, attempt=1)
            for n in (1, 2):
                store.set_image_status(sid, n, status="complete", sha256=f"{n:064x}",
                                       provider_request_id=f"original-{n}")
            original = store.get_image(sid, 1)
            revised = [slides[0], {**slides[1], "image_prompt": "Source-corrected beat 2"}]
            store.seed_images(sid, revised, plan_hash="b" * 64, model=GPT_IMAGE_MODEL, attempt=1)
            retained = store.get_image(sid, 1)
            self.assertEqual(retained["status"], "complete")
            for key in ("request_key", "provider_request_id", "sha256"):
                self.assertEqual(retained[key], original[key])
            self.assertEqual(store.get_image(sid, 2)["status"], "queued")
            # Unchanged local text is NOT sufficient if the shared policy changes.
            store.seed_images(sid, [{**revised[0], "generation_context_sha256": "d" * 64}, revised[1]],
                              plan_hash="e" * 64, model=GPT_IMAGE_MODEL, attempt=1)
            self.assertEqual(store.get_image(sid, 1)["status"], "queued")
            # A migrated database must also reopen in the next server process.
            reopened = AudioStore(Path(name) / "state.sqlite3")
            self.assertEqual(reopened.get_image(sid, 1)["request_key"], store.get_image(sid, 1)["request_key"])

    def test_image_scheduler_stops_admission_on_account_quota(self) -> None:
        # Fault injection at the image-call boundary; this tests scheduling,
        # not provider integration or the quality of generated images.
        for workers, quota_number in ((1, 26), (2, 1)):
            with self.subTest(workers=workers), tempfile.TemporaryDirectory(prefix="a2v-quota-") as name:
                store = AudioStore(Path(name) / "state.sqlite3")
                artifacts = ArtifactStore(Path(name) / "output")
                session_id = "QUOT0001"
                artifacts.create_session(session_id)
                store.create_session(
                    session_id=session_id, source_filename="input.m4a", source_path="input.m4a",
                    source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                    reasoning_effort="high", genre="cinematic-storyboard",
                )
                slides = [{"number": n, "start_seconds": n - 1, "end_seconds": n,
                           "topic": f"Beat {n}", "image_prompt": f"Beat {n}"}
                          for n in range(1, 238)]
                store.seed_images(session_id, slides, plan_hash="b" * 64, model=GPT_IMAGE_MODEL, attempt=1)
                # A pre-existing commit must survive even if it isn't reached
                # by this run's scheduler before the account limit arrives.
                store.set_image_status(session_id, 237, status="complete", sha256="c" * 64,
                                       provider_request_id="previous-real-request")
                retained = store.get_image(session_id, 237)
                calls = []
                quota_seen = threading.Event()

                def generate(**kwargs):
                    number = kwargs["slide"]["number"]
                    calls.append(number)
                    if number == quota_number:
                        store.set_image_status(session_id, number, status="failed",
                                               error_code="image_quota_exhausted", error_message="Account quota exhausted.")
                        quota_seen.set()
                        return {"number": number, "status": "failed", "error_code": "image_quota_exhausted",
                                "error_message": "Account quota exhausted."}
                    if workers == 2:
                        self.assertTrue(quota_seen.wait(2))
                    store.set_image_status(session_id, number, status="complete", sha256=f"{number:064x}",
                                           provider_request_id=f"test-boundary-{number}")
                    return {"number": number, "status": "complete"}

                supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
                supervisor.settings = MagicMock(image_workers=workers)
                supervisor.store = store
                supervisor.artifacts = artifacts
                supervisor.events = EventRecorder(store, artifacts)
                supervisor.image_service = MagicMock()
                supervisor._transition = MagicMock()
                supervisor._check_cancel = MagicMock()
                supervisor._generate_one_image = generate
                supervisor._finalize_image_map = MagicMock()
                result = supervisor._ensure_images(session_id=session_id, image_map={"slides": slides},
                                                   plan_hash="b" * 64, attempt=1, lease_id=None,
                                                   cancel_event=threading.Event())
                self.assertIsNone(result)
                self.assertEqual(sorted(calls), list(range(1, 27)) if workers == 1 else [1, 2])
                self.assertEqual(store.get_session(session_id)["error_code"], "image_quota_exhausted")
                self.assertEqual(store.get_session(session_id)["state"], "partial")
                self.assertEqual(store.get_image(session_id, 237), retained)
                self.assertEqual(store.get_image(session_id, max(calls) + 1)["status"], "queued")
                supervisor._finalize_image_map.assert_not_called()

    def test_image_scheduler_continues_after_slide_local_failure(self) -> None:
        for error_code in (None, "image_generation_failed"):
            with self.subTest(error_code=error_code):
                supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
                supervisor.settings = MagicMock(image_workers=2)
                supervisor.store = MagicMock()
                supervisor.artifacts = MagicMock()
                supervisor.artifacts.read_json.return_value = {"text": "Persisted render context"}
                supervisor.events = MagicMock()
                supervisor.image_service = MagicMock()
                supervisor._transition = MagicMock()
                supervisor._check_cancel = MagicMock()
                supervisor._finalize_image_map = MagicMock(return_value=({"finalized": True}, "hash"))
                calls = []

                def generate(**kwargs):
                    self.assertEqual(kwargs["render_context"], "Persisted render context")
                    number = kwargs["slide"]["number"]
                    calls.append(number)
                    if number == 1 and error_code:
                        return {"number": number, "status": "failed", "error_code": error_code,
                                "error_message": "Slide-local failure"}
                    return {"number": number, "status": "complete"}

                supervisor._generate_one_image = generate
                result = supervisor._ensure_images(session_id="QUOT0001",
                                                   image_map={"slides": [{"number": n} for n in range(1, 5)]},
                                                   plan_hash="b" * 64, attempt=1, lease_id=None,
                                                   cancel_event=threading.Event())
                self.assertEqual(sorted(calls), [1, 2, 3, 4])
                if error_code:
                    self.assertIsNone(result)
                    self.assertEqual(supervisor.store.set_error.call_args.kwargs["code"], "image_generation_partial")
                    supervisor._finalize_image_map.assert_not_called()
                else:
                    self.assertEqual(result, ({"finalized": True}, "hash"))
                    supervisor.store.set_error.assert_not_called()

    def test_artifacts_reject_traversal_and_keep_hashes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            written = artifacts.write_bytes("ABCD1234", "images/001.png", b"bytes")
            self.assertEqual(artifacts.verify("ABCD1234", "images/001.png", written["sha256"])["bytes"], 5)
            with self.assertRaises(ArtifactPathError):
                artifacts.write_bytes("ABCD1234", "../escape.txt", b"no")
            with self.assertRaises(ArtifactPathError):
                artifacts.write_bytes("ABCD1234", "C:/escape.txt", b"no")

    def test_atomic_artifact_commit_retries_a_windows_sharing_violation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            real_replace = os.replace
            attempts = 0

            def replace_after_transient_lock(source, target):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    error = OSError("file is temporarily locked")
                    error.winerror = 32
                    raise error
                return real_replace(source, target)

            with patch("backend.artifact_store.os.name", "nt"), \
                 patch("backend.artifact_store.os.replace", side_effect=replace_after_transient_lock):
                written = artifacts.write_json("ABCD1234", "transcript.live.json", {"segments": [1]})

            self.assertEqual(attempts, 2)
            self.assertEqual(artifacts.read_json("ABCD1234", "transcript.live.json"), {"segments": [1]})
            self.assertEqual(artifacts.verify("ABCD1234", "transcript.live.json", written["sha256"])["bytes"], written["bytes"])

    def test_validated_artifact_writer_keeps_previous_commit_on_rejection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            original = artifacts.write_json("ABCD1234", "plan.md", {"version": 1, "ok": True})
            with self.assertRaises(ArtifactValidationError):
                artifacts.write_json_validated(
                    "ABCD1234", "plan.md", {"version": 1, "ok": False},
                    validator=lambda _value: (_ for _ in ()).throw(ValueError("rejected")),
                )
            self.assertEqual(artifacts.read_json("ABCD1234", "plan.md"), {"version": 1, "ok": True})
            self.assertEqual(artifacts.verify("ABCD1234", "plan.md", original["sha256"])["sha256"], original["sha256"])

    def test_store_recovery_returns_running_session_to_queue(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="medium",
            )
            store.claim_session("ABCD1234", "worker-1")
            store.transition("ABCD1234", "inspecting", lease_id="worker-1")
            with store._connect() as conn:
                conn.execute(
                    "UPDATE sessions SET lease_expires_at = lease_expires_at - 120 WHERE id = ?",
                    ("ABCD1234",),
                )
            self.assertEqual(store.recover_leases(), 1)
            self.assertEqual(store.get_session("ABCD1234")["state"], "queued")

    def test_store_recovery_does_not_reset_a_live_worker_lease(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-live-lease-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="medium",
            )
            store.claim_session("ABCD1234", "worker-live", lease_seconds=3600)
            store.transition("ABCD1234", "inspecting", lease_id="worker-live")

            self.assertEqual(store.recover_leases(), 0)

            session = store.get_session("ABCD1234")
            self.assertEqual(session["state"], "inspecting")
            self.assertEqual(session["worker_lease"], "worker-live")

    def test_planning_retry_keeps_completed_transcript_for_verified_reuse(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-planning-retry-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            store.create_session(
                session_id="PLAN0001", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low",
            )
            store.upsert_transcription(
                "PLAN0001", model="whisper", device="cuda", duration_seconds=42,
                segment_count=8, artifact_path="transcript.json",
                artifact_sha256="b" * 64, status="complete", attempt=1,
                provider="local", language="hindi", completed_seconds=42,
                chunk_index=4,
            )
            store.set_error("PLAN0001", code="outline_invalid", message="planning validation failed")

            retried = store.reset_for_retry("PLAN0001", preserve_transcript=True)

            self.assertEqual(retried["state"], "queued")
            self.assertEqual(store.get_transcription("PLAN0001")["artifact_sha256"], "b" * 64)

    def test_image_retry_preserves_13_completed_frames_after_23_quota_failures(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-image-retry-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            session_id = "AYRG4438"
            store.create_session(
                session_id=session_id, source_filename="input.mp3", source_path="input.mp3",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="xhigh", genre="stick-figure",
            )
            slides = [{
                "number": number, "start_seconds": number - 1, "end_seconds": number,
                "topic": f"Beat {number}", "image_prompt": f"Source-bound beat {number}",
                "source_segment_ids": [number - 1], "template": "module_scene",
            } for number in range(1, 37)]
            plan_hash = "b" * 64
            store.upsert_plan(
                session_id, request_key="committed-plan", transcript_sha256="c" * 64,
                prompt_sha256="d" * 64, model="gpt-6-luna", reasoning_effort="xhigh",
                schema_version=1, plan={"slides": slides}, artifact_path="plan.md",
                artifact_sha256=plan_hash, image_map_path="images.json",
                image_map_sha256="e" * 64, slide_count=36, status="complete", attempt=1,
            )
            store.seed_images(session_id, slides, plan_hash=plan_hash, model=GPT_IMAGE_MODEL, attempt=1)
            for number in range(1, 37):
                if number <= 13:
                    store.set_image_status(
                        session_id, number, status="complete", attempts=1,
                        sha256=f"{number:064x}", width=1536, height=864,
                        provider_request_id=f"committed-{number}",
                        provider_model=CODEX_IMAGE_PROVIDER_MODEL,
                        provider_route=RESPONSES_IMAGE_GENERATION_ROUTE,
                    )
                else:
                    store.set_image_status(
                        session_id, number, status="failed", attempts=1,
                        error_code="image_quota_exhausted", error_message="Subscription quota exhausted.",
                    )
            before = [store.get_image(session_id, number) for number in range(1, 14)]
            store.set_error(session_id, state="partial", code="image_generation_partial",
                            message="23 of 36 image artifacts could not be generated.")

            retried = store.reset_for_image_retry(session_id)

            self.assertEqual(retried["state"], "queued")
            self.assertEqual(retried["attempt"], 1)
            self.assertEqual([store.get_image(session_id, number) for number in range(1, 14)], before)
            store.seed_images(session_id, slides, plan_hash=plan_hash, model=GPT_IMAGE_MODEL, attempt=1)
            self.assertEqual(sum(row["status"] == "complete" for row in store.list_images(session_id)), 13)
            self.assertEqual(sum(row["status"] == "queued" for row in store.list_images(session_id)), 23)
            for original in before:
                retained = store.get_image(session_id, original["number"])
                for key in ("sha256", "request_key", "provider_request_id", "provider_model", "provider_route"):
                    self.assertEqual(retained[key], original[key])

            # Compilation failures have the same durable plan/image checkpoint.
            # They must not return through a planning reset and delete the deck.
            for number in range(14, 37):
                store.set_image_status(session_id, number, status="complete",
                                       sha256=f"{number:064x}", width=1536, height=864)
            deck = store.list_images(session_id)
            for code in ("compiler_failed", "compiler_timeout"):
                store.set_error(session_id, state="failed", code=code, message="Render failed.")
                resumed = store.reset_for_image_retry(session_id)
                self.assertEqual(resumed["attempt"], 1)
                self.assertEqual(store.list_images(session_id), deck)

    def test_store_recovery_preserves_explicitly_excluded_session(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            for session_id, lease_id in (("ABCD1234", "worker-1"), ("EFGH5678", "worker-2")):
                store.create_session(
                    session_id=session_id, source_filename="voice.wav", source_path="input.wav",
                    source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                    reasoning_effort="medium",
                )
                store.claim_session(session_id, lease_id)
                store.transition(session_id, "inspecting", lease_id=lease_id)
            with store._connect() as conn:
                conn.execute(
                    "UPDATE sessions SET lease_expires_at = lease_expires_at - 120 WHERE id = ?",
                    ("EFGH5678",),
                )

            before = store.get_session("ABCD1234")
            self.assertEqual(store.recover_leases(exclude_session_ids=("ABCD1234",)), 1)

            protected = store.get_session("ABCD1234")
            recovered = store.get_session("EFGH5678")
            self.assertEqual(protected["state"], before["state"])
            self.assertEqual(protected["worker_lease"], before["worker_lease"])
            self.assertEqual(protected["updated_at"], before["updated_at"])
            self.assertEqual(recovered["state"], "queued")
            self.assertEqual(
                [item["id"] for item in store.active_sessions(exclude_session_ids=("ABCD1234",))],
                ["EFGH5678"],
            )

    def test_terminal_session_keeps_the_stage_that_needs_attention(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low",
            )
            store.append_event("ABCD1234", stage="transcribing", kind="stage_started", payload={"attempt": 1})
            store.set_error("ABCD1234", code="artifact_error", message="write failed")

            detail = store.session_detail("ABCD1234")

            self.assertEqual(detail["state"], "failed")
            self.assertEqual(detail["failure_stage"], "transcribing")

    def test_contract_status_distinguishes_current_failure_from_legacy_bundle(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-contract-status-") as name:
            root = Path(name)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            for session_id in ("CURR0001", "LEGA0001"):
                artifacts.create_session(session_id)
                store.create_session(
                    session_id=session_id, source_filename="voice.wav", source_path="input.wav",
                    source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                    reasoning_effort="low", transcription_language="english",
                )
            store.set_error(
                "CURR0001", code="claim_extraction_invalid",
                message="Claim extraction failed for outline node 1.2: exact validator rule.",
            )
            current = inspect_session_contract(store=store, artifacts=artifacts, session_id="CURR0001")
            self.assertEqual(current["status"], "failed_current")
            self.assertIn("exact validator rule", current["message"])

            store.upsert_plan(
                "LEGA0001", request_key="legacy-request", transcript_sha256="a" * 64,
                prompt_sha256="b" * 64, model="gpt-6-luna", reasoning_effort="low",
                schema_version=PLANNER_CONTRACT_VERSION - 1, plan={}, artifact_path="plan.md",
                artifact_sha256="c" * 64, image_map_path="images.json", image_map_sha256="d" * 64,
                slide_count=2, status="complete", attempt=1,
            )
            legacy = inspect_session_contract(store=store, artifacts=artifacts, session_id="LEGA0001")
            self.assertEqual(legacy["status"], "legacy")
            self.assertNotEqual(current["status"], legacy["status"])

    def test_release_blocker_does_not_relabel_verified_current_contract(self) -> None:
        session_id = "CURR0002"
        transcript_hash = "t" * 64
        plan_hash = "p" * 64
        image_map_hash = "m" * 64
        claim_hash = "c" * 64
        image_hash = "i" * 64
        video_hash = "v" * 64
        plan_document = {
            "session_id": session_id,
            "attempt": 1,
            "request_key": "request-1",
            "transcript_sha256": transcript_hash,
            "claim_extraction_sha256": claim_hash,
            "genre": "education",
            "excluded_node_ids": [],
            "slides": [{"number": 1, "outline_node_id": "1.1", "source_segment_ids": [1]}],
        }
        session = {
            "id": session_id, "state": "completed", "attempt": 1,
            "source_path": "input.m4a", "source_sha256": "a" * 64,
            "transcription_language": "english", "transcript_sha256": transcript_hash,
            "plan_sha256": plan_hash, "image_map_sha256": image_map_hash,
            "video_sha256": video_hash,
        }
        plan_row = {
            "status": "complete", "schema_version": PLANNER_CONTRACT_VERSION,
            "artifact_path": "plan.md", "artifact_sha256": plan_hash,
            "image_map_path": "images.json", "image_map_sha256": image_map_hash,
            "transcript_sha256": transcript_hash, "request_key": "request-1",
            "plan": plan_document,
        }
        image_row = {
            "number": 1, "image_path": "images/001.png", "sha256": image_hash,
            "width": CANVAS["width"], "height": CANVAS["height"], "status": "complete",
            "provider_model": GPT_IMAGE_MODEL,
            "provider_route": RESPONSES_IMAGE_GENERATION_ROUTE,
        }
        image_map = {
            "session_id": session_id, "attempt": 1, "genre": "education",
            "request_key": "request-1", "plan_sha256": plan_hash,
            "claim_extraction_sha256": claim_hash, "excluded_node_ids": [],
            "slides": [{
                "number": 1, "image": "images/001.png", "image_sha256": image_hash,
                "outline_node_id": "1.1", "source_segment_ids": [1],
            }],
        }
        store = MagicMock()
        store.get_session.return_value = session
        store.get_plan.return_value = plan_row
        store.get_transcription.return_value = {
            "status": "complete", "artifact_path": "transcript.json",
            "artifact_sha256": transcript_hash, "duration_seconds": 10.0,
        }
        store.list_images.return_value = [image_row]
        store.get_compilation.return_value = {
            "status": "complete", "image_map_sha256": image_map_hash,
            "sha256": video_hash,
        }
        store.get_visual_review.return_value = {
            "status": "passed", "score": 95,
            "image_map_sha256": image_map_hash, "image_set_sha256": "s" * 64,
            "checks": {key: True for key in (
                "language_and_copy", "template_layout", "concept_visuals",
                "annotations_and_safe_area", "readability_and_watermark",
            )}, "frame_evidence": [], "attestation": "A complete current-frame review attestation.",
        }
        artifacts = MagicMock()
        artifacts.verify.side_effect = lambda _session_id, _path, digest=None: {
            "sha256": digest or claim_hash,
        }
        read_json = {
            "audio-probe.json": {"duration_seconds": 10.0},
            "transcript.json": {"language": "english", "segments": [{"id": 1}]},
            "outline-preflight.json": {},
            "outline.json": {},
            "claim-extraction.json": {},
            "plan.md": {},
            "images.json": image_map,
        }
        artifacts.read_json.side_effect = lambda _session_id, path: read_json[path]

        with patch("backend.session_contract.get_source_identity", return_value={
            "version": 1, "revision": "abc", "tree_sha256": "d" * 64,
            "status": "dirty", "release_eligible": False,
        }), patch("backend.session_contract.canonical_transcript", return_value={
            "segments": [{"id": 1}],
        }), patch("backend.session_contract.validate_outline_preflight"), \
                patch("backend.session_contract.validate_outline", return_value={
                    "sections": [{"nodes": [{"id": "1.1"}]}],
                }), patch("backend.session_contract.validate_claim_extraction", return_value={
                    "claims": [{"outline_node_id": "1.1", "statements": ["fact"]}],
                }), patch("backend.session_contract.validate_plan", return_value=plan_document), \
                patch("backend.session_contract.validate_image_map"), \
                patch("backend.session_contract.validate_frame_evidence", return_value=[]), \
                patch("backend.session_contract.validate_review_attestation"), \
                patch("backend.session_contract.image_set_sha256", return_value="s" * 64):
            result = inspect_session_contract(
                store=store, artifacts=artifacts, session_id=session_id,
                require_images=True, require_release=True,
            )

        self.assertEqual(result["status"], "current", result)
        self.assertTrue(result["is_current"])
        self.assertFalse(result["release_ready"])
        self.assertTrue(result["video_ready"])
        self.assertIn("source_revision_not_clean_or_unavailable", result["reasons"])

    def test_plan_failure_closes_only_an_in_flight_plan_row(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-plan-status-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low",
            )
            store.upsert_plan(
                "ABCD1234", request_key="running-request", transcript_sha256="a" * 64,
                prompt_sha256="b" * 64, model="gpt-6-luna", reasoning_effort="low",
                schema_version=12, plan={}, artifact_path="plan.md",
                artifact_sha256=None, image_map_path="images.json", image_map_sha256=None,
                slide_count=0, status="running", attempt=1,
            )
            store.set_plan_error("ABCD1234", code="plan_invalid", message="validator output")
            failed = store.get_plan("ABCD1234")
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["error_code"], "plan_invalid")
            self.assertEqual(failed["error_message"], "validator output")

            store.upsert_plan(
                "ABCD1234", request_key="complete-request", transcript_sha256="a" * 64,
                prompt_sha256="b" * 64, model="gpt-6-luna", reasoning_effort="low",
                schema_version=12, plan={}, artifact_path="plan.md",
                artifact_sha256="c" * 64, image_map_path="images.json", image_map_sha256="d" * 64,
                slide_count=1, status="complete", attempt=1,
            )
            store.set_plan_error("ABCD1234", code="later_failure", message="must not replace commit")
            self.assertEqual(store.get_plan("ABCD1234")["status"], "complete")

    def test_render_stays_locked_when_image_generation_stops_partial(self) -> None:
        supervisor = PipelineSupervisor.__new__(PipelineSupervisor)
        supervisor.settings = type("SettingsStub", (), {"job_timeout_seconds": 30})()
        supervisor.store = MagicMock()
        supervisor.store.claim_session.return_value = {"id": "ABCD1234", "attempt": 1}
        supervisor.store.get_session.return_value = {"id": "ABCD1234", "state": "partial"}
        supervisor.events = MagicMock()
        supervisor._stopping = threading.Event()
        supervisor._check_cancel = MagicMock()
        supervisor._transition = MagicMock()
        supervisor._ensure_probe = MagicMock(return_value={"duration_seconds": 3.0})
        supervisor._ensure_transcript = MagicMock(return_value={"segments": []})
        supervisor._ensure_plan = MagicMock(
            return_value=({}, {"slides": [{"number": 1}]}, "p" * 64, "m" * 64),
        )
        supervisor._ensure_images = MagicMock()
        supervisor._compile = MagicMock()
        supervisor._write_manifest = MagicMock()

        PipelineSupervisor._run_session(supervisor, "ABCD1234", threading.Event())

        supervisor._ensure_images.assert_called_once()
        supervisor._compile.assert_not_called()
        supervisor.store.list_images.assert_not_called()

    def test_events_are_durable_and_redacted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            root = Path(name)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="private", model="gpt-6-luna",
                reasoning_effort="medium",
            )
            recorder = EventRecorder(store, artifacts)
            event = recorder.emit("ABCD1234", stage="planning", kind="started", prompt="private", access_token="secret")
            self.assertEqual(event["payload"]["prompt"], "[redacted]")
            self.assertEqual(event["payload"]["access_token"], "[redacted]")
            replay = store.events_after("ABCD1234")
            self.assertEqual(replay[0]["id"], event["id"])
            self.assertNotIn("private", artifacts.read_bytes("ABCD1234", "events.jsonl").decode("utf-8"))

    def test_plan_validation_rejects_timeline_gaps(self) -> None:
        plan = {
            "version": 2,
            "title": "A story",
            "transcript_language": "english",
            "visual_language": {"palette": ["warm"], "lighting": "soft", "continuity": "fixed"},
            "coverage_policy": {"mode": "continuous", "description": "continuous"},
            "slides": [
                {"number": 1, "outline_node_id": "1.1", "start_seconds": 0, "end_seconds": 1, "topic": "one", "narrative_purpose": "open", "template": "hero", "on_image_text": {"heading": "Opening", "key_points": [], "keywords": [], "speaker_note": ""}, "scene_subject": "A wide opening view of the lesson subject", "source_segment_ids": [0]},
                {"number": 2, "outline_node_id": "1.2", "start_seconds": 1.5, "end_seconds": 2, "topic": "two", "narrative_purpose": "close", "template": "hero", "on_image_text": {"heading": "Closing", "key_points": [], "keywords": [], "speaker_note": ""}, "scene_subject": "A wide closing synthesis of the lesson subject", "source_segment_ids": [1]},
            ],
        }
        with self.assertRaises(PlanValidationError):
            validate_plan(plan, duration_seconds=2, segment_ids=[0, 1])

    def test_image_artifact_preserves_off_ratio_edges_and_normalizes_to_16_by_9(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            root = Path(name)
            settings = Settings.from_environment(Path.cwd())
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            source = Image.new("RGB", (800, 450), (120, 80, 40))
            raw = BytesIO()
            source.save(raw, format="JPEG")
            service = ImageGenerationService(settings=settings, artifacts=artifacts, provider=lambda **_: raw.getvalue())
            slide = {"number": 1, "template": "split_teach", "image_prompt": "a detailed image prompt"}
            result = service.prepare_artifact(service.generate(session_id="ABCD1234", slide=slide, plan_hash="p" * 64), slide=slide)
            with Image.open(BytesIO(result["bytes"])) as image:
                self.assertEqual((image.width, image.height, image.format), (1536, 864, "PNG"))
            invalid = Image.new("RGB", (800, 600), BASE_NAVY_RGB)
            invalid_bytes = BytesIO()
            invalid.save(invalid_bytes, format="PNG")
            from backend.image_generation_service import ImageAspectRatioError
            with self.assertRaises(ImageAspectRatioError):
                service.prepare_artifact(invalid_bytes.getvalue(), slide=slide)

    def test_non_16_by_9_image_triggers_regeneration_request(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-aspect-retry-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            events = EventRecorder(store, artifacts)
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna", reasoning_effort="low",
            )
            slide = {
                "number": 1, "outline_node_id": "1.1", "start_seconds": 0.0, "end_seconds": 5.0,
                "template": "full_scene", "image_prompt": "A calm desk.", "negative_prompt": "none",
                "source_segment_ids": [0], "image": "images/001.png", "generation_context_sha256": "c" * 64,
            }
            store.seed_images("ABCD1234", [slide], plan_hash="p" * 64, model=GPT_IMAGE_MODEL, attempt=1)
            calls: list[dict[str, Any]] = []

            def fake_provider(**kwargs: Any) -> dict[str, Any]:
                calls.append(kwargs)
                size = (800, 600) if len(calls) == 1 else (1536, 864)
                buf = BytesIO()
                Image.new("RGB", size, (30, 60, 90)).save(buf, format="PNG")
                return {
                    "bytes": buf.getvalue(), "request_id": f"req-{len(calls)}",
                    "provider_model": GPT_IMAGE_MODEL, "route": RESPONSES_IMAGE_GENERATION_ROUTE,
                }

            supervisor = PipelineSupervisor(
                settings=settings, store=store, artifacts=artifacts, events=events,
                image_service=ImageGenerationService(settings=settings, artifacts=artifacts, provider=fake_provider),
            )
            try:
                result = supervisor._generate_one_image(
                    session_id="ABCD1234", slide=slide, plan_hash="p" * 64, attempt=1,
                    cancel_event=threading.Event(), render_context="",
                )
            finally:
                supervisor.stop()
            self.assertEqual(result["status"], "complete")
            self.assertEqual(len(calls), 2)
            self.assertIn("ASPECT RATIO CORRECTION", calls[1]["prompt"])
            self.assertNotEqual(calls[0]["request_key"], calls[1]["request_key"])

    def test_image_generation_uses_template_quality_and_locked_size(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            requests: list[dict[str, Any]] = []

            def provider(**kwargs):
                requests.append(kwargs)
                return b"provider-bytes"

            service = ImageGenerationService(settings=settings, artifacts=artifacts, provider=provider)
            for number, template, expected_quality in ((1, "split_teach", "high"), (2, "full_scene", "high"), (3, "hero", "high")):
                service.generate(
                    session_id="ABCD1234",
                    slide={"number": number, "template": template, "image_prompt": f"prompt {number}"},
                    plan_hash="p" * 64,
                )

        self.assertEqual([request["quality"] for request in requests], ["high", "high", "high"])
        self.assertEqual([request["size"] for request in requests], [IMAGE_GENERATION_SIZE] * 3)

    def test_transient_overload_protocol_error_becomes_retryable_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")

            def provider(**kwargs):
                raise OpenAIProtocolError(
                    "OpenAI returned an incomplete image response: Our servers are currently overloaded. Please try again later."
                )

            service = ImageGenerationService(settings=settings, artifacts=artifacts, provider=provider)
            with self.assertRaises(ImageRateLimited):
                service.generate(
                    session_id="ABCD1234",
                    slide={"number": 1, "template": "full_scene", "image_prompt": "prompt"},
                    plan_hash="p" * 64,
                )

    def test_outline_density_rejects_a_long_section_that_stops_at_three_leaves(self) -> None:
        with self.assertRaises(OutlineValidationError):
            validate_outline({
                "version": 1,
                "title": "Long lesson",
                "transcript_language": "english",
                "preflight": [{
                    "number": 1, "title": "One long section", "start_seconds": 0, "end_seconds": 180,
                    "planned_nodes": ["setup", "mechanism", "payoff"],
                }],
                "sections": [{
                    "number": 1, "title": "One long section", "start_seconds": 0, "end_seconds": 180,
                    "nodes": [],
                }],
            }, duration_seconds=180, segment_ids=[], expected_language="english")

    def test_outline_validation_reports_all_oversized_leaves_in_one_repair(self) -> None:
        payload = {
            "version": 1,
            "title": "Long lesson",
            "transcript_language": "english",
            "transcript_sha256": "a" * 64,
            "preflight": [{
                "number": 1, "title": "Section", "start_seconds": 0, "end_seconds": 160.1,
                "planned_nodes": ["opening", "middle", "bridge", "closing"],
            }],
            "sections": [{
                "number": 1,
                "title": "Section",
                "nodes": [
                    {"id": "node-one", "title": "Opening", "start_seconds": 0, "end_seconds": 76, "narrative_role": "hook", "key_points": ["one", "two"], "speaker_note": "", "template": "hero", "source_segment_ids": [1]},
                    {"id": "node-two", "title": "Middle", "start_seconds": 76, "end_seconds": 152, "narrative_role": "explanation", "key_points": ["three", "four"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [2]},
                    {"id": "node-three", "title": "Bridge", "start_seconds": 152, "end_seconds": 155, "narrative_role": "transition", "key_points": ["five", "six"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [3]},
                    {"id": "node-four", "title": "Closing", "start_seconds": 155, "end_seconds": 160.1, "narrative_role": "closing", "key_points": ["seven", "eight"], "speaker_note": "", "template": "hero", "source_segment_ids": [4]},
                ],
            }],
        }
        with self.assertRaises(OutlineValidationError) as raised:
            validate_outline(
                payload, duration_seconds=160.1, segment_ids=[1, 2, 3, 4],
                expected_language="english", expected_transcript_sha256="a" * 64,
            )
        self.assertEqual([issue.node_id for issue in raised.exception.issues], ["1.1", "1.2"])

    def test_outline_validation_accepts_extra_split_leaves_above_preflight_floor(self) -> None:
        payload = {
            "version": 1,
            "title": "Split lesson",
            "transcript_language": "english",
            "preflight": [{
                "number": 1, "title": "Section", "start_seconds": 0, "end_seconds": 180,
                "planned_nodes": ["opening", "middle", "bridge", "closing"],
            }],
            "sections": [{
                "number": 1,
                "title": "Section",
                "start_seconds": 0,
                "end_seconds": 180,
                "nodes": [
                    {"id": "one", "title": "Opening", "start_seconds": 0, "end_seconds": 36, "narrative_role": "hook", "key_points": ["one", "two"], "speaker_note": "", "template": "hero", "source_segment_ids": [1]},
                    {"id": "two", "title": "Middle A", "start_seconds": 36, "end_seconds": 72, "narrative_role": "explanation", "key_points": ["three", "four"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [2]},
                    {"id": "three", "title": "Middle B", "start_seconds": 72, "end_seconds": 108, "narrative_role": "mechanism", "key_points": ["five", "six"], "speaker_note": "", "template": "full_scene", "source_segment_ids": [3]},
                    {"id": "four", "title": "Middle C", "start_seconds": 108, "end_seconds": 144, "narrative_role": "example", "key_points": ["seven", "eight"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [4]},
                    {"id": "five", "title": "Closing", "start_seconds": 144, "end_seconds": 180, "narrative_role": "closing", "key_points": ["nine", "ten"], "speaker_note": "", "template": "hero", "source_segment_ids": [5]},
                ],
            }],
        }
        outline = validate_outline(
            payload, duration_seconds=180, segment_ids=[1, 2, 3, 4, 5], expected_language="english",
        )
        self.assertEqual(len(outline["sections"][0]["nodes"]), 5)

    def test_outline_and_image_prompt_enforce_the_educational_contract(self) -> None:
        outline = validate_outline({
            "version": 1,
            "title": "वायुमंडल",
            "transcript_language": "hindi",
            "preflight": [{"number": 1, "title": "वायुमंडल का खाका", "start_seconds": 0, "end_seconds": 3, "planned_nodes": ["आरंभ", "व्याख्या", "समापन"]}],
            "sections": [{
                "number": 1,
                "title": "वायु की परतें",
                "start_seconds": 0,
                "end_seconds": 3,
                "nodes": [
                    {"id": "section-1-node-1", "title": "परिचय", "start_seconds": 0, "end_seconds": 1, "narrative_role": "hook", "key_points": ["वायुमंडल सुरक्षा कवच है", "जीवन के लिए इसका महत्व है"], "speaker_note": "", "template": "hero", "source_segment_ids": [0]},
                    {"id": "1.2", "title": "मुख्य तथ्य", "start_seconds": 1, "end_seconds": 2, "narrative_role": "explanation", "key_points": ["पाँच प्रमुख परतें", "हर परत की भूमिका अलग है"], "speaker_note": "यह बात याद रखें", "template": "split_teach", "source_segment_ids": [1]},
                    {"id": "1.3", "title": "निष्कर्ष", "start_seconds": 2, "end_seconds": 3, "narrative_role": "closing", "key_points": ["जीवन की रक्षा", "परतें मिलकर सुरक्षा देती हैं"], "speaker_note": "", "template": "hero", "source_segment_ids": [2]},
                ],
            }],
        }, duration_seconds=3, segment_ids=[0, 1, 2], expected_language="hindi")
        self.assertEqual(len(outline["sections"][0]["nodes"]), 3)
        self.assertEqual(outline["sections"][0]["nodes"][0]["id"], "1.1")
        self.assertEqual(outline["sections"][0]["title"], "वायु की परतें")
        prompt = compose_image_prompt({
            "template": "split_teach",
            "scene_subject": "A clean cross-section of Earth showing the five atmospheric layers as one coherent educational diagram",
            "on_image_text": {
                "heading": "वायुमंडल की पाँच परतें",
                "key_points": ["क्षोभमंडल: मौसम", "समतापमंडल: ओज़ोन"],
                "keywords": ["क्षोभमंडल", "ओज़ोन"],
                "speaker_note": "यह बात याद रखें",
            },
        }, transcript_language="hindi")
        self.assertIn("वायुमंडल की पाँच परतें", prompt)
        self.assertIn("Devanagari only", prompt)
        self.assertIn("ONE CONTINUOUS SCENE", prompt)
        self.assertIn("TEXT-FIRST COMPOSITION", prompt)
        self.assertIn("NO PER-BULLET ICONS", prompt)
        self.assertIn("THREE-TIER TYPE HIERARCHY", prompt)
        self.assertIn("SEQUENCE CHAIN BELOW BULLETS", prompt)
        self.assertIn("LITERAL CAMERA POSITION", prompt)
        self.assertNotIn("Right 62%", prompt)
        self.assertIn("AVOID:", prompt)
        self.assertNotIn("Creative direction:", prompt)

    def test_visual_brief_distinguishes_excluded_content_from_positive_requests(self) -> None:
        directives = (
            "अभ्यर्थी की तनावपूर्ण मुद्रा और चेहरे का भाव परीक्षा-पूर्व घबराहट को वहन करते हैं, बिना कोई काल्पनिक माप या संकेत जोड़े।",
            "A nervous learner at a desk, without any fantasy effects or energy beams.",
            "Avoid fantasy effects and glowing portals; show the learner's tense posture.",
            "काल्पनिक माप नहीं दिखाना; चेहरे का तनाव दिखाना।",
        )
        for directive in directives:
            with self.subTest(directive=directive):
                _validate_physical_visual_brief({
                    "scene_subject": "A nervous learner seated at a real desk.",
                    "metaphor": {"name": "exam nerves", "visual_logic": directive},
                }, node_id="9.15", template="full_scene")
        for directive in (
            "No fantasy effects, but add a glowing portal behind the learner.",
            "Without fantasy effects, add an energy beam.",
            "काल्पनिक माप नहीं दिखाना; एक प्रकाश स्तंभ जोड़ें।",
        ):
            with self.subTest(positive_directive=directive):
                with self.assertRaises(PlanValidationError):
                    _validate_physical_visual_brief({
                        "scene_subject": "A learner at a desk.",
                        "metaphor": {"name": "exam nerves", "visual_logic": directive},
                    }, node_id="9.15", template="full_scene")

    def test_visual_brief_reports_the_actual_nested_field(self) -> None:
        with self.assertRaises(PlanValidationError) as caught:
            _validate_physical_visual_brief({
                "scene_subject": "A nervous learner at a real desk.",
                "metaphor": {"name": "exam nerves", "visual_logic": "A glowing portal appears behind the learner."},
            }, node_id="9.15", template="full_scene")
        self.assertEqual(caught.exception.issues[0].field, "metaphor.visual_logic")

    def test_visual_brief_rejects_fantasy_filler_and_large_type_one_companions(self) -> None:
        with self.assertRaises(PlanValidationError):
            _validate_physical_visual_brief(
                {
                    "scene_subject": "A large right-side companion illustration of an astronaut with a rocket trail",
                    "metaphor": {"name": "fantasy flight", "visual_logic": "A dramatic science-fiction spectacle."},
                },
                node_id="1.2",
                template="split_teach",
            )
        with self.assertRaises(PlanValidationError):
            _validate_physical_visual_brief(
                {
                    "scene_subject": "A real atmosphere cross-section",
                    "metaphor": {"name": "energy beam", "visual_logic": "An invented energy beam divides the sky."},
                },
                node_id="1.3",
                template="full_scene",
            )

    def test_split_teach_rejects_bullet_icons_and_named_item_artifacts(self) -> None:
        with self.assertRaises(PlanValidationError):
            _normalise_bullet_icon_concepts(
                ["molecule icon"],
                node_id="1.2",
                template="split_teach",
                point_count=2,
                keywords=["one", "two"],
                points=["One fact", "Two facts"],
            )
        with self.assertRaises(PlanValidationError):
            _normalise_embedded_artifact(
                {
                    "kind": "named_items",
                    "items": [
                        {"label": "first", "icon_concept": "first icon", "order": 1},
                        {"label": "second", "icon_concept": "second icon", "order": 2},
                    ],
                },
                node_id="1.2",
                language="english",
                required=False,
                template="split_teach",
            )

    def test_split_teach_provider_repairs_stay_text_first_and_source_scoped(self) -> None:
        slide = {
            "topic": "वायुमंडल की सुरक्षा",
            "narrative_purpose": "Explain the protective idea",
            "scene_subject": "A human flight path beside a full-height bottle and a calm atmosphere diagram",
            "on_image_text": {
                "heading": "वायुमंडल की सुरक्षा",
                "key_points": ["वायुमंडल सुरक्षा देता है", "जीवन इसके भीतर चलता है"],
            },
        }
        repaired_subject = _normalise_split_scene_subject(slide["scene_subject"])
        self.assertNotIn("human", repaired_subject.casefold())
        self.assertNotIn("bottle", repaired_subject.casefold())
        self.assertNotIn("मानव", repaired_subject)
        self.assertNotIn("पात्र", repaired_subject)
        _validate_physical_visual_brief(
            {"scene_subject": repaired_subject, "metaphor": {"name": "protective field", "visual_logic": "A continuous field keeps the lesson subject visible."}},
            node_id="1.2",
            template="split_teach",
        )
        repaired_metaphor = {
            key: _normalise_split_scene_subject(value)
            for key, value in {
                "name": "कमरा और घर का दृश्य",
                "visual_logic": "A calm room gives the explanation a scenic setting.",
            }.items()
        }
        self.assertNotIn("कमरा", " ".join(repaired_metaphor.values()))
        self.assertNotIn("room", " ".join(repaired_metaphor.values()).casefold())
        _validate_physical_visual_brief(
            {"scene_subject": "A continuous text-first explanation of the lesson subject", "metaphor": repaired_metaphor},
            node_id="1.2",
            template="split_teach",
        )

        repaired_artifact = _repair_required_artifact_input(
            raw={
                "kind": "named_items",
                "items": [
                    {"label": "first", "icon_concept": "first thing", "order": 1},
                    {"label": "second", "icon_concept": "second thing", "order": 2},
                ],
            },
            slide=slide,
            node_id="1.2",
            template="split_teach",
            language="hindi",
            points=slide["on_image_text"]["key_points"],
            keywords=["सुरक्षा", "जीवन"],
            required=False,
        )
        self.assertEqual(repaired_artifact, {"kind": "none", "items": []})

    def test_plan_validation_normalizes_scenic_cues_inside_split_metaphor(self) -> None:
        def hero(number: int, node_id: str, start: int, end: int, heading: str) -> dict[str, Any]:
            return {
                "number": number, "outline_node_id": node_id,
                "start_seconds": start, "end_seconds": end,
                "topic": heading, "narrative_purpose": "open or close the lesson",
                "template": "hero",
                "on_image_text": {"heading": heading, "key_points": [], "keywords": [], "speaker_note": ""},
                "scene_subject": "A calm continuous educational view of the lesson subject",
                "metaphor": {"name": "subject horizon", "visual_logic": "The view establishes the lesson subject."},
                "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []},
                "text_box_region": "quiet title region", "source_segment_ids": [number - 1],
            }

        normalized = validate_plan(
            {
                "version": 2,
                "title": "A lesson",
                "transcript_language": "english",
                "coverage_policy": {"mode": "continuous", "description": "continuous"},
                "slides": [
                    hero(1, "1.1", 0, 1, "Opening"),
                    {
                        "number": 2, "outline_node_id": "1.2",
                        "start_seconds": 1, "end_seconds": 2,
                        "topic": "A text-first explanation",
                        "narrative_purpose": "teach two connected facts",
                        "template": "split_teach",
                        "on_image_text": {
                            "heading": "Two connected facts",
                            "key_points": ["The first fact is clear", "The second fact follows"],
                            "keywords": ["first", "second"], "speaker_note": "",
                        },
                        "scene_subject": "A continuous text-first explanation of the lesson subject",
                        "metaphor": {
                            "name": "A room and house scene",
                            "visual_logic": "A calm room gives the explanation a scenic setting.",
                        },
                        "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []},
                        "text_box_region": "left text region", "source_segment_ids": [1],
                    },
                    hero(3, "1.3", 2, 3, "Closing"),
                ],
            },
            duration_seconds=3, segment_ids=[0, 1, 2],
        )
        split = normalized["slides"][1]
        metaphor_text = " ".join(split["metaphor"].values()).casefold()
        self.assertNotIn("room", metaphor_text)
        self.assertNotIn("house", metaphor_text)

    def test_plan_validation_allows_a_quarantined_leading_node(self) -> None:
        outline_nodes = {
            "1.1": {
                "template": "hero", "start_seconds": 0, "end_seconds": 1,
                "source_segment_ids": [0], "speaker_note": "",
            },
            "1.2": {
                "template": "hero", "start_seconds": 1, "end_seconds": 2,
                "source_segment_ids": [1], "speaker_note": "",
            },
        }
        normalized = validate_plan(
            {
                "version": 2,
                "title": "A lesson",
                "transcript_language": "english",
                "coverage_policy": {
                    "mode": "hold_last",
                    "description": "The first eligible frame covers the quarantined leading interval.",
                },
                "slides": [{
                    "number": 1,
                    "outline_node_id": "1.2",
                    "start_seconds": 1,
                    "end_seconds": 2,
                    "topic": "Closing lesson frame",
                    "narrative_purpose": "close the lesson",
                    "template": "hero",
                    "on_image_text": {
                        "heading": "Closing lesson frame",
                        "key_points": [], "keywords": [], "speaker_note": "",
                    },
                    "scene_subject": "A calm continuous educational view of the lesson subject",
                    "metaphor": {
                        "name": "subject horizon",
                        "visual_logic": "The horizon establishes the lesson subject.",
                    },
                    "diegetic_annotations": [],
                    "embedded_artifact": {"kind": "none", "items": []},
                    "text_box_region": "quiet title region",
                    "source_segment_ids": [1],
                }],
            },
            duration_seconds=2,
            segment_ids=[0, 1],
            expected_language="english",
            outline_nodes=outline_nodes,
            claim_map={"1.2": []},
            excluded_node_ids={"1.1"},
        )
        self.assertEqual(normalized["excluded_node_ids"], ["1.1"])
        self.assertEqual(normalized["slides"][0]["start_seconds"], 0.0)
        self.assertEqual(normalized["slides"][0]["outline_node_id"], "1.2")

    def test_split_teach_provider_repairs_ordered_facts_to_a_sequence_only(self) -> None:
        slide = {
            "topic": "जल चक्र का क्रम",
            "narrative_purpose": "Teach the sequence",
            "scene_subject": "A continuous text-first explanation of water moving from evaporation to clouds",
            "on_image_text": {
                "heading": "जल चक्र का क्रम",
                "key_points": ["पहले पानी वाष्प बनता है", "फिर बादल बनते हैं"],
            },
        }
        repaired_artifact = _repair_required_artifact_input(
            raw={"kind": "hierarchy", "items": []},
            slide=slide,
            node_id="1.2",
            template="split_teach",
            language="hindi",
            points=slide["on_image_text"]["key_points"],
            keywords=["वाष्प", "बादल"],
            required=False,
        )
        self.assertEqual(repaired_artifact["kind"], "sequence")
        self.assertEqual([item["order"] for item in repaired_artifact["items"]], [1, 2])

    def test_full_scene_contract_keeps_measurements_bullets_and_concept_specificity(self) -> None:
        full = {
            "number": 2,
            "outline_node_id": "1.2",
            "topic": "Atmosphere layers",
            "narrative_purpose": "Compare the measured layers",
            "template": "full_scene",
            "on_image_text": {
                "heading": "वायुमंडल की परतें",
                "key_points": [
                    "पहली परत पृथ्वी की सतह से बारह किलोमीटर तक फैली है।",
                    "ध्रुवों पर यह परत आठ किलोमीटर तक रह जाती है।",
                ],
                "keywords": ["बारह किलोमीटर", "आठ किलोमीटर"],
                "bullet_icon_concepts": [],
                "speaker_note": "",
            },
            "scene_subject": "A measured atmospheric boundary showing two real layer heights above Earth",
            "metaphor": {"name": "bounded atmospheric layers", "visual_logic": "Two real layer boundaries make the measured heights visible."},
            "diegetic_annotations": [
                {"quantity_kind": "spatial_position", "device": "spatial_scale", "label": "12 किलोमीटर", "detail": "वायुमंडल की पहली सीमा"},
                {"quantity_kind": "spatial_position", "device": "spatial_scale", "label": "8 किलोमीटर", "detail": "ध्रुवों की सीमा"},
            ],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "middle-left quiet region beside the measured atmosphere",
        }
        full["palette"] = select_concept_palette(full)
        prompt = compose_image_prompt(full, transcript_language="hindi")
        self.assertIn("FULL-SCENE FACT STRUCTURE", prompt)
        self.assertIn("QUANTITY-KIND DEVICE LOCK", prompt)
        self.assertIn("DEVICE FAMILY: spatial_scale", prompt)
        self.assertIn("FULL-CANVAS COVERAGE", prompt)
        with self.assertRaises(PlanValidationError):
            validate_plan(
                {
                    "version": 2,
                    "title": "वायुमंडल",
                    "transcript_language": "hindi",
                    "coverage_policy": {"mode": "continuous", "description": "continuous"},
                    "slides": [
                        {
                            "number": 1, "outline_node_id": "1.1", "start_seconds": 0, "end_seconds": 1,
                            "topic": "आरंभ", "narrative_purpose": "open", "template": "hero",
                            "on_image_text": {"heading": "आरंभ", "key_points": [], "keywords": [], "bullet_icon_concepts": [], "speaker_note": ""},
                            "scene_subject": "A calm Earth horizon opening the lesson from low orbit",
                            "metaphor": {"name": "Earth horizon", "visual_logic": "The horizon establishes the lesson subject."},
                            "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []},
                            "text_box_region": "quiet title region", "source_segment_ids": [0],
                        },
                        {**full, "number": 2, "outline_node_id": "1.2", "start_seconds": 1, "end_seconds": 2},
                        {
                            "number": 3, "outline_node_id": "1.3", "start_seconds": 2, "end_seconds": 3,
                            "topic": "समापन", "narrative_purpose": "close", "template": "hero",
                            "on_image_text": {"heading": "समापन", "key_points": [], "keywords": [], "bullet_icon_concepts": [], "speaker_note": ""},
                            "scene_subject": "A calm Earth horizon closing the lesson from low orbit",
                            "metaphor": {"name": "Earth horizon", "visual_logic": "The horizon closes the lesson."},
                            "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []},
                            "text_box_region": "quiet title region", "source_segment_ids": [2],
                        },
                    ],
                },
                duration_seconds=3,
                segment_ids=[0, 1, 2],
            )

    def test_hindi_annotations_allow_source_faithful_notation_and_match_equivalent_values(self) -> None:
        self.assertEqual(
            _missing_measurement_values(
                _measurement_values("चार सौ किलोमीटर और एक प्रतिशत"),
                "400 किलोमीटर ऊपर और लगभग 1%",
            ),
            [],
        )
        annotations = _normalise_annotations(
            [
                {"quantity_kind": "proportion", "device": "relative_amount", "label": "78%", "detail": "नाइट्रोजन का अनुपात"},
                {"quantity_kind": "identity", "device": "identity_label", "label": "CO₂", "detail": "कार्बन डाइऑक्साइड की सीमा"},
            ],
            node_id="2.1", template="full_scene", language="hindi",
        )
        self.assertEqual(annotations[0]["label"], "78%")
        self.assertEqual(annotations[1]["label"], "CO₂")
        with self.assertRaises(PlanValidationError):
            _validate_visible_language(
                "ordinary English words", "hindi", "annotation label",
                allow_technical_annotation=True,
            )

    def test_hindi_descriptions_translate_the_known_uv_display_token(self) -> None:
        description = _normalise_description(
            "ओजोन अणु UV ऊर्जा को अवशोषित करके ऊष्मा में बदलते हैं।",
            heading="ओजोन परत", language="hindi", node_id="4.3",
        )
        self.assertIn("पराबैंगनी", description)
        self.assertNotIn("UV", description)

    def test_hindi_visible_copy_translates_gps_token_before_language_validation(self) -> None:
        self.assertEqual(
            _validate_visible_language("बिना GPS का सफर", "hindi", "heading"),
            "बिना जीपीएस का सफर",
        )

    def test_hindi_visible_copy_translates_gi_token_without_losing_the_claim(self) -> None:
        self.assertEqual(
            _validate_visible_language(
                "बालाघाट का चिन्नौर चावल GI टैग वाला है।", "hindi", "description",
            ),
            "बालाघाट का चिन्नौर चावल जीआई टैग वाला है।",
        )

    def test_hindi_question_heading_is_repaired_to_a_declarative_title(self) -> None:
        heading = _normalise_declarative_heading(
            "तापमान क्यों पलटता है?",
            language="hindi",
            field="slide 14 on_image_text.heading",
        )
        self.assertEqual(heading, "तापमान के पलटने का कारण")
        self.assertFalse(_is_question_like(heading))
        self.assertEqual(
            _validate_visible_language(heading, "hindi", "heading"),
            heading,
        )

    def test_mid_sentence_hindi_question_copy_is_rejected(self) -> None:
        with self.assertRaises(PlanValidationError):
            _validate_visible_language(
                "ऊँचाई बढ़ने पर तापमान क्यों बदलता है, यह मुख्य प्रश्न है।",
                "hindi",
                "key point",
            )

    def test_claim_extraction_rejects_question_copy_before_stage_two(self) -> None:
        outline_nodes = {
            "1.1": {"template": "split_teach", "source_segment_ids": [0]},
            "1.2": {"template": "hero", "source_segment_ids": [1]},
        }
        with self.assertRaises(ClaimExtractionValidationError):
            validate_claim_extraction(
                {
                    "version": 1,
                    "transcript_language": "hindi",
                    "claims": [
                        {"outline_node_id": "1.1", "source_segment_ids": [0], "statements": ["क्यों आकाश नीला है?", "प्रकाश का प्रभाव है"]},
                        {"outline_node_id": "1.2", "source_segment_ids": [1], "statements": []},
                    ],
                },
                outline_nodes=outline_nodes, segment_ids=[0, 1], expected_language="hindi",
            )

    def test_claim_extraction_preserves_compound_totality_from_source(self) -> None:
        # QSFQ9780 node 3.15: provider writes the Hindi compound without a space.
        for source in (
            "इल्यूजन ओफ कॉम्पिटेंस मतलब सबकुछ आने का ब्रहम",
            "इल्यूजन ऑफ कॉम्पिटेंस मतलब सब कुछ आने का भ्रम",
            "The illusion of competence means believing you know everything.",
        ):
            with self.subTest(source=source):
                result = validate_claim_extraction(
                    {"version": 1, "transcript_language": "hindi", "claims": [{
                        "outline_node_id": "3.15", "source_segment_ids": [103],
                        "statements": ["सब कुछ आने का भ्रम दक्षता का भ्रम कहलाता है।"],
                    }]},
                    outline_nodes={"3.15": {"template": "full_scene", "source_segment_ids": [103]}},
                    segment_ids=[103], expected_language="hindi",
                    transcript_segments=[{"id": 103, "text": source}],
                )
                self.assertEqual(result["claims"][0]["statements"],
                                 ["सब कुछ आने का भ्रम दक्षता का भ्रम कहलाता है।"])

    def test_claim_extraction_qualifies_recurring_absolute_provider_wording(self) -> None:
        result = validate_claim_extraction(
            {
                "version": 1,
                "transcript_language": "hindi",
                "claims": [{
                    "outline_node_id": "1.1",
                    "source_segment_ids": [0],
                    "statements": [
                        "कार्बन डाइऑक्साइड न होने पर पृथ्वी जम जाएगी।",
                        "ओजोन के बिना सूर्य की किरणें हमारे ग्रह को पूरी तरह नष्ट कर देंगी।",
                    ],
                }],
            },
            outline_nodes={"1.1": {"template": "split_teach", "source_segment_ids": [0]}},
            segment_ids=[0], expected_language="hindi",
        )

        statements = result["claims"][0]["statements"]
        self.assertIn("संभावना", statements[0])
        self.assertIn("संभावना", statements[1])
        self.assertNotIn("जम जाएगी", statements[0])
        self.assertNotIn("पूरी तरह नष्ट कर देंगी", statements[1])

    def test_claim_extraction_uses_attached_transcript_evidence_for_absolute_wording(self) -> None:
        transcript_segments = [
            {"id": 21, "text": "Without ozone, sun's rays will destroy our planets completely."},
            {"id": 22, "text": "Gases with less than 1% of their share are running the life cycle of the entire planet."},
            {"id": 127, "text": "Some gas particles get enough energy to escape Earth's gravity forever."},
        ]
        result = validate_claim_extraction(
            {
                "version": 1,
                "transcript_language": "hindi",
                "claims": [{
                    "outline_node_id": "1.1",
                    "source_segment_ids": [21, 22],
                    "statements": [
                        "ओजोन के बिना सूर्य की किरणें ग्रह को पूरी तरह नष्ट कर सकती हैं।",
                        "एक प्रतिशत से कम हिस्से वाली गैसें भी पूरे ग्रह के जीवनचक्र को चला सकती हैं।",
                    ],
                }],
            },
            outline_nodes={"1.1": {"template": "split_teach", "source_segment_ids": [21, 22]}},
            segment_ids=[21, 22, 127], expected_language="hindi",
            transcript_segments=transcript_segments,
        )
        self.assertEqual(result["claims"][0]["statements"][0], "ओजोन के बिना सूर्य की किरणें ग्रह को पूरी तरह नष्ट कर सकती हैं।")
        self.assertEqual(result["claims"][0]["statements"][1], "एक प्रतिशत से कम हिस्से वाली गैसें भी पूरे ग्रह के जीवनचक्र को चला सकती हैं।")
        with self.assertRaises(ClaimExtractionValidationError) as raised:
            validate_claim_extraction(
                {
                    "version": 1,
                    "transcript_language": "hindi",
                    "claims": [{
                        "outline_node_id": "1.1",
                        "source_segment_ids": [127],
                        "statements": [
                            "हर गैस का कण हमेशा पृथ्वी से बाहर निकल जाता है।",
                            "पृथ्वी पूरी तरह नष्ट हो जाती है।",
                        ],
                    }],
                },
                outline_nodes={"1.1": {"template": "split_teach", "source_segment_ids": [127]}},
                segment_ids=[127], expected_language="hindi",
                transcript_segments=transcript_segments,
            )
        self.assertEqual(raised.exception.issues[0].node_id, "1.1")

    def test_source_faithful_escape_wording_is_not_rejected_by_substring_match(self) -> None:
        transcript_segments = [
            {
                "id": 128,
                "text": (
                    "एक्सोस्फियर से कुछ गैस के कण इतनी उर्जा पा लेते हैं कि वे "
                    "पृथ्वी की ग्रेविटी से हमेशा के लिए एस्केप कर जाते हैं।"
                ),
            },
            {"id": 129, "text": "यह वायुमंडलीय पलायन कहलाता है।"},
        ]
        result = validate_claim_extraction(
            {
                "version": 1,
                "transcript_language": "hindi",
                "claims": [{
                    "outline_node_id": "9.1",
                    "source_segment_ids": [128, 129],
                    "statements": [
                        "कुछ गैस कण पृथ्वी के गुरुत्वाकर्षण से हमेशा के लिए बाहर निकल जाते हैं।",
                        "इस घटना को वायुमंडलीय पलायन कहा जाता है।",
                    ],
                }],
            },
            outline_nodes={"9.1": {"template": "split_teach", "source_segment_ids": [128, 129]}},
            segment_ids=[128, 129],
            expected_language="hindi",
            transcript_segments=transcript_segments,
        )
        self.assertIn("हमेशा के लिए बाहर", result["claims"][0]["statements"][0])

    def test_claim_extraction_rejects_universal_amplification_of_a_partial_source(self) -> None:
        with self.assertRaises(ClaimExtractionValidationError) as raised:
            validate_claim_extraction(
                {
                    "version": 1,
                    "transcript_language": "hindi",
                    "claims": [{
                        "outline_node_id": "1.1",
                        "source_segment_ids": [127],
                        "statements": [
                            "हर गैस का कण हमेशा पृथ्वी से बाहर निकल जाता है।",
                            "पृथ्वी पूरी तरह नष्ट हो जाती है।",
                        ],
                    }],
                },
                outline_nodes={"1.1": {"template": "split_teach", "source_segment_ids": [127]}},
                segment_ids=[127], expected_language="hindi",
                transcript_segments=[{
                    "id": 127,
                    "text": "Some gas particles get enough energy to escape Earth's gravity forever.",
                }],
            )
        self.assertEqual(raised.exception.issues[0].offending_text, "हर गैस का कण हमेशा पृथ्वी से बाहर निकल जाता है।")

    def test_claim_extraction_accepts_source_backed_qualified_boundary_language(self) -> None:
        result = validate_claim_extraction(
            {
                "version": 1,
                "transcript_language": "hindi",
                "claims": [{
                    "outline_node_id": "6.3",
                    "source_segment_ids": [115, 116, 117],
                    "statements": [
                        "विरल होता शहर और शुरू होता राजमार्ग के बीच हमेशा एक स्पष्ट रेखा नहीं होती।",
                        "यह परिवर्तन धीरे-धीरे होता है।",
                    ],
                }],
            },
            outline_nodes={"6.3": {"template": "split_teach", "source_segment_ids": [115, 116, 117]}},
            segment_ids=[115, 116, 117], expected_language="hindi",
            transcript_segments=[
                {"id": 115, "text": "वायुमंडल के कण धीरे धीरे कम होते जाते हैं। यह एक क्रमिक बदलाव है।"},
                {"id": 116, "text": "जैसे कोई शहर धीरे धीरे खत्म होता है और हाइवे शुरू हो जाता है?"},
                {"id": 117, "text": "एक line नहीं खींच सकते कि कहाँ शहर खत्म हुआ। वो बस धीरे धीरे विरल होता जाता है।"},
            ],
        )
        self.assertEqual(
            result["claims"][0]["statements"][0],
            "विरल होता शहर और शुरू होता राजमार्ग के बीच हमेशा एक स्पष्ट रेखा नहीं होती।",
        )

    def test_partial_claim_validation_keeps_valid_nodes_and_targets_the_bad_index(self) -> None:
        normalized, issues = validate_claim_extraction_partial(
            {
                "version": 1,
                "transcript_language": "english",
                "claims": [
                    {"outline_node_id": "1.1", "source_segment_ids": [0], "statements": ["First fact", "Second fact"]},
                    {"outline_node_id": "1.2", "source_segment_ids": [1], "statements": ["What is this?"]},
                ],
            },
            outline_nodes={
                "1.1": {"template": "split_teach", "source_segment_ids": [0]},
                "1.2": {"template": "full_scene", "source_segment_ids": [1]},
            },
            segment_ids=[0, 1], expected_language="english",
        )
        self.assertEqual([item["outline_node_id"] for item in normalized["claims"]], ["1.1"])
        self.assertEqual(issues[0].node_id, "1.2")
        self.assertEqual(issues[0].claim_index, 1)
        self.assertEqual(issues[0].path, "claims[1].statements")

    def test_gas_scene_brief_can_be_repaired_without_a_literal_object_metaphor(self) -> None:
        repaired = _neutralise_gas_literal_language("एक गैसीय पेय को गिलास में दिखाया गया है")
        self.assertIn("गैसीय प्रवाह", repaired)
        self.assertIn("वायुमंडलीय क्षेत्र", repaired)
        self.assertFalse(_has_misleading_gas_metaphor({
            "topic": "atmospheric gas",
            "scene_subject": repaired,
            "metaphor": {"name": "particle flow", "visual_logic": "Particles move through the atmosphere."},
        }))

    def test_compiled_visual_prompts_carry_type_specific_structure_and_negative_rules(self) -> None:
        split = {
            "number": 2,
            "outline_node_id": "1.2",
            "topic": "Mountain layers",
            "narrative_purpose": "Explain the sequence",
            "template": "split_teach",
            "on_image_text": {
                "heading": "Mountain layers",
                "key_points": ["The base supports the range", "The summit marks the highest level"],
                "keywords": ["base", "summit"],
                "speaker_note": "",
            },
            "scene_subject": "A cutaway mountain range showing its actual layers from base to summit",
            "metaphor": {"name": "ascending mountain path", "visual_logic": "The path rises through the real layers from foundation to summit."},
            "diegetic_annotations": [],
            "embedded_artifact": {"kind": "sequence", "items": [{"label": "base", "icon_concept": "foundation", "order": 1}, {"label": "summit", "icon_concept": "peak", "order": 2}]},
            "text_box_region": "left text panel",
        }
        split["palette"] = select_concept_palette(split)
        split_prompt = compose_image_prompt(split, transcript_language="english")
        self.assertIn("ONE BOLD GOLD KEYWORD PER BULLET", split_prompt)
        self.assertIn("NO PER-BULLET ICONS", split_prompt)
        self.assertNotIn("ICON MAPPING", split_prompt)
        self.assertIn("THREE-TIER TYPE HIERARCHY", split_prompt)
        self.assertIn("SEQUENCE CHAIN BELOW BULLETS", split_prompt)
        self.assertIn("COPY STACK ORDER", split_prompt)
        self.assertIn("EMPTY ICON COLUMN", split_prompt)
        self.assertIn("SPLIT TEACH TYPE SCALE LOCK", split_prompt)
        self.assertIn("heading must be at least 1.8x the bullet-body size", split_prompt)
        self.assertIn("SEQUENCE LEFT EDGE LOCK", split_prompt)
        self.assertIn("exactly the copy stack's left edge", split_prompt)
        self.assertIn("final content in the text region, with nothing below it", split_prompt)
        self.assertIn("Do not reserve an icon gutter", split_prompt)
        self.assertIn("BACKGROUND TEXTURE LAYER", split_prompt)
        self.assertIn("ascending mountain path", split_prompt)
        self.assertIn("independent companion illustration", negative_prompt_for_template("split_teach"))
        self.assertIn("icon beside bullet text", negative_prompt_for_template("split_teach"))
        self.assertIn("TYPE 1 FINAL LOCK", split_prompt)
        self.assertNotIn("ICON MAPPING", split_prompt)
        self.assertNotIn("meaning-tied icon concept", split_prompt)

        atmosphere_split = dict(split)
        atmosphere_split.update({
            "topic": "Ozone ultraviolet absorption",
            "scene_subject": "A calm side-on ozone layer where ultraviolet sunlight is absorbed above Earth",
            "metaphor": {"name": "ozone filter layer", "visual_logic": "The ozone layer absorbs ultraviolet energy in the same atmospheric field."},
        })
        atmosphere_prompt = compose_image_prompt(atmosphere_split, transcript_language="english")
        self.assertIn("PRIMARY VISUAL ANCHOR", atmosphere_prompt)
        self.assertIn("distinct ozone layer", atmosphere_prompt)
        self.assertNotIn("Air/atmosphere uses only the low-orbit Earth curved-horizon setting", atmosphere_prompt)

        comparison = {
            "number": 4,
            "outline_node_id": "1.4",
            "topic": "With and without atmospheric protection",
            "narrative_purpose": "Compare the two physical states",
            "template": "full_scene",
            "on_image_text": {"heading": "Atmospheric protection", "key_points": ["Protection bends incoming energy", "Without it the surface receives more energy"], "keywords": ["Protection", "Without"], "speaker_note": ""},
            "scene_subject": "One continuous atmosphere showing the protected surface and the unprotected condition in a physically connected field",
            "metaphor": {"name": "connected protection boundary", "visual_logic": "One boundary shows the contrast between the two physical conditions."},
            "diegetic_annotations": [{"quantity_kind": "identity", "device": "identity_label", "label": "protection boundary", "detail": "the atmospheric edge"}],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "upper-left quiet region",
        }
        comparison["palette"] = select_concept_palette(comparison)
        comparison_prompt = compose_image_prompt(comparison, transcript_language="english")
        self.assertIn("one continuous physical field", comparison_prompt)
        self.assertIn("no divider, seam, boxed panels, or paired posters", comparison_prompt)
        self.assertNotIn("separated by a clear divider", comparison_prompt)
        self.assertIn("detached caption panels", negative_prompt_for_template("full_scene"))

        full = {
            "number": 3,
            "outline_node_id": "1.3",
            "topic": "Temperature inversion",
            "narrative_purpose": "Show the mechanism",
            "template": "full_scene",
            "on_image_text": {"heading": "Temperature inversion", "key_points": ["Warm air traps cooler air"], "keywords": ["traps"], "speaker_note": ""},
            "scene_subject": "A vertical atmosphere cross-section showing warm air above cooler air with a measured boundary",
            "metaphor": {"name": "layered temperature ruler", "visual_logic": "A vertical ruler makes the trapped cooler layer physically visible."},
            "diegetic_annotations": [{"quantity_kind": "identity", "device": "identity_label", "label": "inversion boundary", "detail": "warm air above cooler air"}],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "middle-left quiet region beside the open atmosphere",
        }
        full["palette"] = select_concept_palette(full)
        full_prompt = compose_image_prompt(full, transcript_language="english")
        self.assertIn("DIEGETIC ANNOTATIONS", full_prompt)
        self.assertIn("EMPTY-REGION TEXT BOX", full_prompt)
        self.assertIn("QUANTITY KIND: identity", full_prompt)
        self.assertIn("DEVICE FAMILY: identity_label", full_prompt)
        self.assertIn("missing or unlabeled diegetic structure", negative_prompt_for_template("full_scene"))
        self.assertIn("FINAL FULL-SCENE RELATIONSHIP LOCK", full_prompt)

        hero = {
            "number": 1,
            "topic": "Atmosphere title",
            "narrative_purpose": "Open the lesson",
            "template": "hero",
            "on_image_text": {
                "heading": "The atmosphere",
                "key_points": ["Earth has a protective atmosphere"],
                "keywords": [],
                "speaker_note": "",
            },
            "scene_subject": "A realistic Earth from low orbit with one visible atmospheric layer",
            "metaphor": {"name": "single atmospheric shell", "visual_logic": "The visible shell shows the real atmosphere around Earth."},
            "diegetic_annotations": [],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "lower-left quiet region",
        }
        hero_prompt = compose_image_prompt(hero, transcript_language="english")
        self.assertIn("HERO STRUCTURE", hero_prompt)
        self.assertIn("TITLE HIERARCHY", hero_prompt)
        self.assertIn("LITERAL CAMERA POSITION", hero_prompt)
        self.assertIn("generic spectacle", negative_prompt_for_template("hero"))
        self.assertIn("FINAL HERO RESTRAINT LOCK", hero_prompt)

    def test_hero_process_summary_does_not_require_a_diagram_annotation(self) -> None:
        hero = {
            "topic": "सवाल पूछते रहिए",
            "narrative_purpose": "समापन में पूरे तंत्र का सार",
            "scene_subject": "A calm closing view of the atmosphere as one connected life-support system",
            "on_image_text": {
                "heading": "सवाल पूछते रहिए",
                "key_points": ["वायुमंडल की परतें जीवन और मौसम से जुड़ी हैं।"],
            },
        }
        self.assertFalse(_requires_hero_annotation(hero))

    def test_concept_palette_keeps_fixed_anchors_but_changes_by_subject(self) -> None:
        atmosphere = select_concept_palette({"topic": "atmosphere", "scene_subject": "A vertical atmosphere layer diagram"})
        thermal = select_concept_palette({"topic": "ablation", "scene_subject": "A meteor losing mass to heat and friction"})
        self.assertNotEqual(atmosphere["id"], thermal["id"])
        self.assertEqual(atmosphere["base_color"], thermal["base_color"])
        self.assertEqual(atmosphere["key_term_accent"], thermal["key_term_accent"])

    def test_concept_palette_hard_caps_domain_heavy_decks(self) -> None:
        from collections import Counter
        import math

        selected = []
        for _ in range(26):
            palette = select_concept_palette(
                {
                    "topic": "वायुमंडलीय भूगोल",
                    "scene_subject": "A geography map of atmospheric regions and terrain",
                    "on_image_text": {"heading": "वायुमंडलीय भूगोल", "key_points": ["मानचित्र और क्षेत्र"]},
                },
                prior_palette_ids=tuple(selected),
            )
            selected.append(palette["id"])
        counts = Counter(selected)
        self.assertLessEqual(max(counts.values()), math.ceil(len(selected) / 3))

    def test_subscription_image_adapter_returns_real_tool_result(self) -> None:
        source = Image.new("RGB", (320, 180), (150, 90, 40))
        encoded = BytesIO()
        source.save(encoded, format="PNG")
        server = FakeImageAppServer([{
            "method": "item/completed",
            "params": {
                "threadId": "thread-1", "turnId": "turn-1",
                "item": {
                    "type": "imageGeneration", "id": "ig_test",
                    "status": "completed", "result": base64.b64encode(encoded.getvalue()).decode("ascii"),
                    "failure": None,
                },
            },
        }])
        generator = CodexAppServerImageGenerator(
            auth_path=Path("auth.json"), cwd=Path.cwd(),
            session_factory=lambda **_kwargs: server,
        )
        result = generator.generate(prompt="a warm paper texture")
        self.assertEqual(result["request_id"], "ig_test")
        self.assertEqual(result["provider_model"], CODEX_IMAGE_PROVIDER_MODEL)
        self.assertEqual(result["route"], "chatgpt-subscription-codex-app-server")
        self.assertEqual(result["b64_json"], base64.b64encode(encoded.getvalue()).decode("ascii"))

    def test_subscription_image_adapter_maps_usage_limit(self) -> None:
        server = FakeImageAppServer([{
            "method": "item/completed",
            "params": {
                "threadId": "thread-1", "turnId": "turn-1",
                "item": {
                    "type": "imageGeneration", "id": "ig_limited",
                    "status": "failed", "result": "",
                    "failure": {"type": "usageLimitExceeded", "limitId": "image", "resetsAt": 2_000_000_000},
                },
            },
        }])
        generator = CodexAppServerImageGenerator(
            auth_path=Path("auth.json"), cwd=Path.cwd(),
            session_factory=lambda **_kwargs: server,
        )
        with self.assertRaises(OpenAIImageQuotaExceeded) as context:
            generator.generate(prompt="a warm paper texture")
        self.assertEqual(context.exception.reset_at, 2_000_000_000)

    def test_subscription_image_adapter_interrupts_on_cancellation(self) -> None:
        cancel_event = threading.Event()
        server = FakeImageAppServer(on_notification=lambda _server: cancel_event.set())
        generator = CodexAppServerImageGenerator(
            auth_path=Path("auth.json"), cwd=Path.cwd(),
            session_factory=lambda **_kwargs: server,
        )
        with self.assertRaises(OpenAICancelled):
            generator.generate(prompt="a warm paper texture", cancel_event=cancel_event)
        self.assertEqual(server.interrupts, [{"thread_id": "thread-1", "turn_id": "turn-1", "timeout": 5.0}])

    def test_image_capability_is_fail_closed_without_auth(self) -> None:
        status = image_capability()
        self.assertFalse(status["available"])
        self.assertEqual(status["status"], "not_authenticated")
        self.assertEqual(status["model"], GPT_IMAGE_MODEL)
        self.assertFalse(image_capability(authenticated=True)["available"])

    def test_real_ffmpeg_compiler_commits_verified_mp4(self) -> None:
        root = Path.cwd()
        ffmpeg_dir = configure_local_ffmpeg(root)
        if ffmpeg_dir is None:
            self.skipTest("portable or system FFmpeg is unavailable")
        with tempfile.TemporaryDirectory(prefix="a2v-test-") as name:
            temp = Path(name)
            ffmpeg = str(ffmpeg_dir / ("ffmpeg.exe" if shutil.which("ffmpeg") is None else "ffmpeg"))
            if not Path(ffmpeg).is_file():
                ffmpeg = shutil.which("ffmpeg") or ffmpeg
            audio = temp / "source.wav"
            subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-ar", "16000", "-ac", "1", str(audio)], check=True)
            artifacts = ArtifactStore(temp / "output")
            artifacts.create_session("ABCD1234")
            image = Image.new("RGB", (1536, 864), (180, 112, 64))
            image_bytes = BytesIO()
            image.save(image_bytes, format="PNG")
            first_image_artifact = artifacts.write_bytes("ABCD1234", "images/001.png", image_bytes.getvalue())
            second_image = Image.new("RGB", (1536, 864), (40, 120, 210))
            second_image_bytes = BytesIO()
            second_image.save(second_image_bytes, format="PNG")
            second_image_artifact = artifacts.write_bytes("ABCD1234", "images/002.png", second_image_bytes.getvalue())
            claim_artifact = artifacts.write_json("ABCD1234", "claim-extraction.json", {"version": 1, "transcript_language": "english", "claims": []})
            hero_slide = {"number": 1, "outline_node_id": "1.1", "topic": "test", "narrative_purpose": "test", "template": "hero", "on_image_text": {"heading": "Test", "key_points": [], "keywords": [], "speaker_note": ""}, "scene_subject": "A calm wide view introducing the lesson subject", "metaphor": {"name": "wide lesson horizon", "visual_logic": "A horizon reveals the subject as one coherent connected system."}, "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []}, "text_box_region": "lower center focal area"}
            hero_slide["palette"] = select_concept_palette(hero_slide)
            image_one = {"number": 1, "outline_node_id": "1.1", "start_seconds": 0.0, "end_seconds": 0.5, "image": "images/001.png", "topic": "test", "narrative_purpose": "test", "template": "hero", "visual_type": "opening", "on_image_text": hero_slide["on_image_text"], "scene_subject": hero_slide["scene_subject"], "metaphor": hero_slide["metaphor"], "diegetic_annotations": hero_slide["diegetic_annotations"], "embedded_artifact": hero_slide["embedded_artifact"], "text_box_region": hero_slide["text_box_region"], "palette": hero_slide["palette"], "claim_statements": [], "image_prompt": compose_image_prompt(hero_slide, transcript_language="english"), "negative_prompt": negative_prompt_for_template("hero"), "size": IMAGE_GENERATION_SIZE, "quality": "high", "final_file": "001.png", "transcript_language": "english", "source_segment_ids": [0], "image_sha256": first_image_artifact["sha256"]}
            image_two = {**image_one, "number": 2, "outline_node_id": "1.2", "start_seconds": 0.5, "end_seconds": 1.0, "image": "images/002.png", "visual_type": "closing", "final_file": "002.png", "image_sha256": second_image_artifact["sha256"]}
            image_map = {"version": 2, "session_id": "ABCD1234", "transcript_language": "english", "canvas": dict(CANVAS), "audio_duration_seconds": 1.0, "gap_policy": {"mode": "hold_last", "description": "hold"}, "visual_language": {"palette": ["warm"], "lighting": "soft", "continuity": "fixed"}, "claim_extraction": "claim-extraction.json", "claim_extraction_sha256": claim_artifact["sha256"], "slides": [image_one, image_two]}
            result = compile_session(session_id="ABCD1234", audio_path=audio, duration_seconds=1.0, artifacts=artifacts, settings=replace(Settings.from_environment(root), job_timeout_seconds=120), image_map=image_map)
            self.assertEqual((result["width"], result["height"], result["audio_codec"]), (1536, 864, "aac"))
            self.assertEqual(result["transition"], "dark_dip")
            self.assertTrue(artifacts.exists("ABCD1234", "video.mp4"))
            def sample_at(seconds: float) -> tuple[int, int, int]:
                sampled = subprocess.run(
                    [ffmpeg, "-v", "error", "-ss", str(seconds), "-i", str(artifacts.session_dir("ABCD1234") / "video.mp4"),
                     "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                    check=True, capture_output=True,
                )
                with Image.open(BytesIO(sampled.stdout)) as frame:
                    return frame.convert("RGB").getpixel((768, 432))
            before, middle, after = sample_at(0.2), sample_at(0.5), sample_at(0.8)
            self.assertGreater(before[0], before[2])
            self.assertLess(max(middle), 70)
            self.assertGreater(max(middle), 10)
            self.assertLessEqual(middle[1], middle[0] + 20)
            self.assertLessEqual(middle[1], middle[2] + 20)
            self.assertGreater(after[2], after[0])


if __name__ == "__main__":
    unittest.main()
