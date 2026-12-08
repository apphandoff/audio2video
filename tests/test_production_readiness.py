from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

from PIL import Image

from backend.artifact_store import ArtifactStore, sha256_file
from backend.audio_store import AudioStore
from backend.config import Settings
from backend.env_utils import configure_local_ffmpeg
from backend.events import EventRecorder
from backend.image_generation_service import ImageGenerationService
from backend.jobs import PipelineSupervisor
from backend.openai_integration import (
    GPT_IMAGE_MODEL,
    ProviderUsage,
    RESPONSES_IMAGE_GENERATION_ROUTE,
    ResponseResult,
)
from backend.planning_service import PlanningService


class ProductionReadinessE2ETest(unittest.TestCase):
    """Exercise claim isolation through normalized frames and real FFmpeg.

    The planner and image provider are deterministic test adapters on purpose;
    this is a bounded failure-recovery harness, not a claim that an external
    provider was contacted. The image normalizer, artifact store, event log,
    state machine, and compiler are the production implementations.
    """

    @staticmethod
    def _result(payload: dict[str, object], number: int) -> ResponseResult:
        return ResponseResult(
            payload=payload,
            raw_text=json.dumps(payload, ensure_ascii=False),
            request_id=f"controlled-request-{number}",
            time_to_first_byte=0.01,
            duration_seconds=0.02,
            usage=ProviderUsage(
                input_tokens=1, output_tokens=1, total_tokens=2,
                cached_input_tokens=0, reasoning_tokens=0,
            ),
            finish_reason="stop",
        )

    @staticmethod
    def _hero(number: int, node_id: str, start: float, end: float, heading: str, source_id: int) -> dict[str, object]:
        return {
            "number": number, "outline_node_id": node_id,
            "start_seconds": start, "end_seconds": end,
            "topic": heading, "narrative_purpose": "open or close the lesson",
            "template": "hero",
            "on_image_text": {
                "heading": heading, "description": "A calm lesson frame.",
                "key_points": [], "keywords": [], "bullet_icon_concepts": [],
                "speaker_note": "",
            },
            "scene_subject": "A calm Earth horizon opening the lesson",
            "metaphor": {
                "name": "Earth horizon",
                "visual_logic": "The horizon establishes the lesson subject.",
            },
            "diegetic_annotations": [],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "quiet title region",
            "source_segment_ids": [source_id],
        }

    def test_exhausted_claim_isolated_and_remaining_pipeline_compiles(self) -> None:
        preflight = {
            "version": 1, "title": "Three beats", "transcript_language": "english",
            "sections": [{
                "number": 1, "title": "The lesson", "start_seconds": 0, "end_seconds": 3,
                "planned_nodes": ["open", "middle", "close"],
            }],
        }
        tree = {
            "version": 1, "title": "Three beats", "transcript_language": "english",
            "sections": [{
                "number": 1, "title": "The lesson", "start_seconds": 0, "end_seconds": 3,
                "nodes": [
                    {"id": "1.1", "title": "Open", "start_seconds": 0, "end_seconds": 1,
                     "narrative_role": "hook", "key_points": ["Opening fact", "Opening context"],
                     "speaker_note": "", "template": "hero", "source_segment_ids": [0]},
                    {"id": "1.2", "title": "Middle", "start_seconds": 1, "end_seconds": 2,
                     "narrative_role": "explanation", "key_points": ["Middle fact", "Middle context"],
                     "speaker_note": "", "template": "full_scene", "source_segment_ids": [1]},
                    {"id": "1.3", "title": "Close", "start_seconds": 2, "end_seconds": 3,
                     "narrative_role": "closing", "key_points": ["Closing fact", "Closing context"],
                     "speaker_note": "", "template": "hero", "source_segment_ids": [2]},
                ],
            }],
        }
        # The source says nothing absolute. The provider repeatedly amplifies
        # the middle claim, so the deterministic validator must reject it.
        invalid_claims = {
            "version": 1, "transcript_language": "english",
            "claims": [
                {"outline_node_id": "1.1", "source_segment_ids": [0], "statements": []},
                {"outline_node_id": "1.2", "source_segment_ids": [1], "statements": ["Everything is always true"]},
                {"outline_node_id": "1.3", "source_segment_ids": [2], "statements": []},
            ],
        }
        plan = {
            "version": 2, "title": "Three beats", "transcript_language": "english",
            "coverage_policy": {"mode": "continuous", "description": "continuous"},
            "slides": [
                self._hero(1, "1.1", 0, 1, "Opening", 0),
                self._hero(2, "1.3", 2, 3, "Closing", 2),
            ],
        }
        responses: list[dict[str, object]] = [
            preflight, tree, invalid_claims, invalid_claims,
            invalid_claims, invalid_claims, plan,
        ]

        class ControlledPlanningClient:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def request_json(self, _prompt, _schema, **_kwargs):
                payload = responses.pop(0)
                return ProductionReadinessE2ETest._result(payload, 8 - len(responses))

        def image_provider(**_kwargs):
            output = BytesIO()
            Image.new("RGB", (1536, 864), (18, 42, 64)).save(output, format="PNG")
            return {
                "bytes": output.getvalue(),
                "request_id": "controlled-image-request",
                "provider_model": GPT_IMAGE_MODEL,
                "route": RESPONSES_IMAGE_GENERATION_ROUTE,
            }

        with tempfile.TemporaryDirectory(prefix="a2v-production-readiness-") as name:
            root = Path(name)
            (root / "modules").mkdir()
            shutil.copytree(
                Path(__file__).resolve().parents[1] / "modules" / "education",
                root / "modules" / "education",
            )
            settings = Settings.from_environment(root)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            events = EventRecorder(store, artifacts)
            session_id = "EAAA9001"
            artifacts.create_session(session_id)
            source = artifacts.session_dir(session_id) / "input.wav"
            configure_local_ffmpeg(Path(__file__).resolve().parents[1])
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                self.skipTest("ffmpeg is unavailable")
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "anullsrc=r=48000:cl=mono", "-t", "3", str(source)],
                check=True, capture_output=True,
            )
            source_sha = sha256_file(source)
            store.create_session(
                session_id=session_id, source_filename="controlled.wav",
                source_path="input.wav", source_sha256=source_sha,
                custom_prompt="", model="gpt-6-luna", reasoning_effort="low",
                transcription_language="english",
            )
            probe = {"version": 1, "duration_seconds": 3.0, "sample_rate": 48000, "channels": 1}
            artifacts.write_json(session_id, "audio-probe.json", probe)
            transcript = {
                "version": 1, "language": "en", "duration_seconds": 3.0,
                "segments": [
                    {"id": 0, "start_seconds": 0, "end_seconds": 1, "text": "Opening fact", "words": []},
                    {"id": 1, "start_seconds": 1, "end_seconds": 2, "text": "Middle fact without absolute language", "words": []},
                    {"id": 2, "start_seconds": 2, "end_seconds": 3, "text": "Closing fact", "words": []},
                ],
            }
            transcript_artifact = artifacts.write_json(session_id, "transcript.json", transcript)
            store.upsert_transcription(
                session_id, model="controlled", device="cpu", duration_seconds=3,
                segment_count=3, artifact_path="transcript.json",
                artifact_sha256=transcript_artifact["sha256"], status="complete",
                attempt=1, provider="controlled", language="english",
                completed_seconds=3, chunk_index=1,
            )
            store.update_hashes(session_id, transcript_sha256=transcript_artifact["sha256"])
            lease_id = "controlled-worker"
            store.claim_session(session_id, lease_id, lease_seconds=120)
            for state in ("inspecting", "transcribing", "planning"):
                store.transition(session_id, state, lease_id=lease_id)

            planning = PlanningService(
                settings=settings, store=store, artifacts=artifacts,
                client_factory=ControlledPlanningClient,
            )
            planning.run(
                session=store.get_session(session_id), transcript=transcript, attempt=1,
                emit=lambda stage, kind, **payload: events.emit(
                    session_id, stage=stage, kind=kind, **payload,
                ),
            )
            plan_row = store.get_plan(session_id)
            self.assertIsNotNone(plan_row)
            plan_hash = str(plan_row["artifact_sha256"])
            image_map = artifacts.read_json(session_id, "images.json")
            store.seed_images(
                session_id, image_map["slides"], plan_hash=plan_hash,
                model=GPT_IMAGE_MODEL, attempt=1,
            )
            image_service = ImageGenerationService(
                settings=settings, artifacts=artifacts, provider=image_provider,
            )
            supervisor = PipelineSupervisor(
                settings=settings, store=store, artifacts=artifacts, events=events,
                image_service=image_service, planning_service=planning,
            )
            finalized, image_map_hash = supervisor._ensure_images(
                session_id=session_id, image_map=image_map, plan_hash=plan_hash,
                attempt=1, lease_id=lease_id, cancel_event=threading.Event(),
            )
            self.assertEqual(finalized["excluded_node_ids"], ["1.2"])
            self.assertEqual(len(store.list_images(session_id)), 2)
            self.assertTrue(all(item["status"] == "complete" for item in store.list_images(session_id)))
            store.transition(session_id, "reviewing_images", lease_id=lease_id)
            supervisor._compile(
                session=store.get_session(session_id), image_map=finalized,
                image_map_hash=image_map_hash, duration=3.0, attempt=1,
                lease_id=lease_id, cancel_event=threading.Event(),
            )

            self.assertEqual(store.get_session(session_id)["state"], "completed")
            self.assertTrue((artifacts.session_dir(session_id) / "video.mp4").is_file())
            raw_events = [json.loads(line) for line in (artifacts.session_dir(session_id) / "events.jsonl").read_text(encoding="utf-8").splitlines()]
            retries = [item for item in raw_events if item.get("kind") == "validation_retry" and item.get("phase") == "claims"]
            merges = [item for item in raw_events if item.get("kind") == "validation_scoped_merge" and item.get("phase") == "claims"]
            quarantined = [item for item in raw_events if item.get("kind") == "claim_quarantined"]
            self.assertEqual(len(retries), 3)
            self.assertEqual({item["issues"][0]["node_id"] for item in retries}, {"1.2"})
            self.assertEqual(len(merges), 3)
            self.assertTrue(all(item["preserved_claim_count"] == 2 for item in merges))
            self.assertEqual([item["node_id"] for item in quarantined], ["1.2"])
            self.assertTrue(any(item.get("kind") == "committed" and item.get("stage") == "compiling" for item in raw_events))
            self.assertTrue(any(item.get("kind") == "completed" and item.get("stage") == "pipeline" for item in raw_events))


if __name__ == "__main__":
    unittest.main()
