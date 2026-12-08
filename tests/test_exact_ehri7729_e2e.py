"""Structural end-to-end orchestration test for the exact EHRI7729 transcript.

The test uses deterministic in-process provider adapters so the expensive
pipeline boundary can be verified without spending a subscription request.
The deterministic fixture proves ownership, ordering, freshness, and release
gate transitions. Real-provider pixel acceptance remains a separate manual
Stage 3 release gate.
"""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

from backend.artifact_store import ArtifactStore
from backend.audio_store import AudioStore, VISUAL_REVIEW_CHECK_KEYS
from backend.config import Settings
from backend.events import EventRecorder
from backend.image_generation_service import ImageGenerationService
from backend.jobs import PipelineSupervisor
from backend.openai_integration import (
    GPT_IMAGE_MODEL,
    RESPONSES_IMAGE_GENERATION_ROUTE,
    ProviderUsage,
    ResponseResult,
)
from backend.planning_service import (
    CLAIM_EXTRACTION_SCHEMA,
    OUTLINE_TREE_SCHEMA,
    PLANNER_SCHEMA,
    PREFLIGHT_SCHEMA,
    PlanningService,
)
from backend.schemas import validate_image_map, validate_outline
from backend.session_contract import image_set_sha256
from backend.render_contract import select_concept_palette


REPO_ROOT = Path(__file__).resolve().parents[1]
SESSION_ID = "EHRI7729"


def _source_ids(segments: list[dict[str, object]], start: float, end: float) -> list[int]:
    values = [
        int(segment["id"])
        for segment in segments
        if float(segment["end_seconds"]) > start and float(segment["start_seconds"]) < end
    ]
    if values:
        return values
    midpoint = (start + end) / 2
    nearest = min(segments, key=lambda segment: abs(float(segment["start_seconds"]) - midpoint))
    return [int(nearest["id"])]


def _fixture_outline(transcript: dict[str, object], preflight: dict[str, object]) -> dict[str, object]:
    segments = [item for item in transcript["segments"] if isinstance(item, dict)]  # type: ignore[index]
    sections: list[dict[str, object]] = []
    for section in preflight["sections"]:  # type: ignore[index]
        section = dict(section)
        count = len(section["planned_nodes"])  # type: ignore[arg-type]
        start = float(section["start_seconds"])
        end = float(section["end_seconds"])
        nodes: list[dict[str, object]] = []
        for index, planned_title in enumerate(section["planned_nodes"], 1):  # type: ignore[index]
            node_start = round(start + (end - start) * (index - 1) / count, 6)
            node_end = round(end if index == count else start + (end - start) * index / count, 6)
            if int(section["number"]) == 1 and index == 1:  # type: ignore[arg-type]
                template = "hero"
                role = "hook"
            elif int(section["number"]) == 9 and index == count:  # type: ignore[arg-type]
                template = "hero"
                role = "closing"
            elif (int(section["number"]), index) in {(4, 2), (5, 3), (6, 2), (7, 2)}:  # type: ignore[arg-type]
                template = "full_scene"
                role = "mechanism"
            else:
                template = "split_teach"
                role = "explanation"
            title = str(planned_title)[:120]
            nodes.append({
                "id": f"s{int(section['number'])}n{index}",
                "title": title,
                "start_seconds": node_start,
                "end_seconds": node_end,
                "narrative_role": role,
                "key_points": [
                    "मुख्य तथ्य स्पष्ट है",
                    "यह मुख्य तथ्य ध्यान से समझें",
                ],
                "speaker_note": "",
                "template": template,
                "source_segment_ids": _source_ids(segments, node_start, node_end),
            })
        sections.append({
            "number": int(section["number"]),
            "title": str(section["title"]),
            "start_seconds": start,
            "end_seconds": end,
            "nodes": nodes,
        })
    return {
        "version": 1,
        "title": str(preflight["title"]),
        "transcript_language": "hindi",
        "sections": sections,
    }


def _fixture_plan(outline: dict[str, object]) -> dict[str, object]:
    slides: list[dict[str, object]] = []
    number = 0
    for section in outline["sections"]:  # type: ignore[index]
        for node in section["nodes"]:  # type: ignore[index]
            number += 1
            node = dict(node)
            template = str(node["template"])
            if template == "hero":
                points = []
            elif template == "split_teach":
                points = ["मुख्य तथ्य स्पष्ट है", "यह मुख्य तथ्य ध्यान से समझें"]
            else:
                points = ["यह दृश्य मुख्य प्रक्रिया दिखाता है"]
            heading = f"पाठ {number} का सार"
            slide = {
                "number": number,
                "outline_node_id": node["id"],
                "start_seconds": node["start_seconds"],
                "end_seconds": node["end_seconds"],
                "topic": node["title"],
                "narrative_purpose": node["narrative_role"],
                "template": template,
                "on_image_text": {
                    "heading": heading[:160],
                    "key_points": points,
                    "keywords": ["तथ्य", "ध्यान"] if template == "split_teach" else (["प्रक्रिया"] if template == "full_scene" else []),
                    "bullet_icon_concepts": [],
                    "speaker_note": node["speaker_note"],
                },
                "scene_subject": "One continuous educational scene showing the actual lesson subject as one real process in context.",
                "metaphor": {"name": f"physical relationship {number}", "visual_logic": "A spatial relationship directly explains the actual lesson concept in this frame."},
                "diegetic_annotations": (
                    [{"type": "labeled_arrow", "label": "माप", "detail": "मुख्य विषय की माप या दिशा"}]
                    if template in {"full_scene", "hero"} else []
                ),
                "embedded_artifact": ({"kind": "sequence", "items": [{"label": "पहला", "icon_concept": "start marker", "order": 1}, {"label": "दूसरा", "icon_concept": "change marker", "order": 2}]} if template != "hero" else {"kind": "none", "items": []}),
                "text_box_region": "middle-left quiet region" if template == "full_scene" else ("left text panel" if template == "split_teach" else "lower center focal area"),
                "source_segment_ids": node["source_segment_ids"],
            }
            slide["palette"] = select_concept_palette(slide)
            slides.append(slide)
    return {
        "version": 2,
        "title": outline["title"],
        "transcript_language": "hindi",
        "coverage_policy": {
            "mode": "continuous",
            "description": "Every validated outline leaf covers its exact source interval.",
        },
        "slides": slides,
    }


def _fixture_claims(outline: dict[str, object]) -> dict[str, object]:
    claims: list[dict[str, object]] = []
    for section in outline["sections"]:  # type: ignore[index]
        for node in section["nodes"]:  # type: ignore[index]
            template = str(node["template"])
            if template == "hero":
                statements: list[str] = []
            elif template == "split_teach":
                statements = ["मुख्य तथ्य स्पष्ट है", "यह मुख्य तथ्य ध्यान से समझें"]
            else:
                statements = ["यह दृश्य मुख्य प्रक्रिया दिखाता है"]
            claims.append({
                "outline_node_id": node["id"],
                "source_segment_ids": node["source_segment_ids"],
                "statements": statements,
            })
    return {"version": 1, "transcript_language": "hindi", "claims": claims}


class ExactEhri7729E2ETest(unittest.TestCase):
    def test_exact_transcript_reaches_completed_with_all_real_artifact_boundaries(self) -> None:
        source_dir = REPO_ROOT / "output" / SESSION_ID
        required = [source_dir / "input.m4a", source_dir / "transcript.json", source_dir / "audio-probe.json", source_dir / "outline-preflight.json"]
        if not all(path.is_file() for path in required):
            self.skipTest("EHRI7729 source artifacts are not present in this workspace")
        transcript = json.loads((source_dir / "transcript.json").read_text(encoding="utf-8"))
        probe = json.loads((source_dir / "audio-probe.json").read_text(encoding="utf-8"))
        saved_preflight = json.loads((source_dir / "outline-preflight.json").read_text(encoding="utf-8"))
        preflight = {
            "version": 1,
            "title": str(saved_preflight.get("title") or "EHRI7729 lesson"),
            "transcript_language": "hindi",
            "sections": saved_preflight["sections"],
        }
        outline = _fixture_outline(transcript, preflight)
        canonical_outline = validate_outline(
            {**outline, "preflight": preflight["sections"]},
            duration_seconds=float(transcript["duration_seconds"]),
            segment_ids=[int(item["id"]) for item in transcript["segments"]],
            expected_language="hindi",
        )
        plan = _fixture_plan(canonical_outline)
        claims = _fixture_claims(canonical_outline)

        with tempfile.TemporaryDirectory(prefix="a2v-exact-e2e-") as name:
            root = Path(name)
            output_dir = root / "output"
            state_dir = root / "state"
            environment = {
                "AUDIO2VIDEO_OUTPUT_DIR": str(output_dir),
                "AUDIO2VIDEO_STATE_DIR": str(state_dir),
                "AUDIO2VIDEO_IMAGE_WORKERS": "2",
                "AUDIO2VIDEO_JOB_TIMEOUT_SECONDS": "7200",
            }
            with patch.dict(os.environ, environment, clear=False):
                settings = Settings.from_environment(REPO_ROOT)
            if settings.ffmpeg_directory is not None:
                os.environ["PATH"] = str(settings.ffmpeg_directory) + os.pathsep + os.environ.get("PATH", "")
            store = AudioStore(settings.database_path)
            artifacts = ArtifactStore(settings.output_dir)
            artifacts.create_session(SESSION_ID)
            shutil.copyfile(source_dir / "input.m4a", artifacts.session_dir(SESSION_ID) / "input.m4a")
            transcript_artifact = artifacts.write_json(SESSION_ID, "transcript.json", transcript)
            artifacts.write_json(SESSION_ID, "audio-probe.json", probe)
            store.create_session(
                session_id=SESSION_ID,
                source_filename="exact-session.m4a",
                source_path="input.m4a",
                source_sha256=artifacts.verify(SESSION_ID, "input.m4a")["sha256"],
                custom_prompt="",
                model="gpt-6-luna",
                reasoning_effort="medium",
                transcription_language="hindi",
            )
            store.update_hashes(SESSION_ID, transcript_sha256=str(transcript_artifact["sha256"]))
            store.upsert_transcription(
                SESSION_ID, model="whisper-large-v3", device="remote",
                duration_seconds=float(transcript["duration_seconds"]),
                segment_count=len(transcript["segments"]), artifact_path="transcript.json",
                artifact_sha256=str(transcript_artifact["sha256"]), status="complete", attempt=1,
                provider="groq-1", language="hindi", completed_seconds=float(transcript["duration_seconds"]),
            )

            class FixturePlanningClient:
                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return None

                def request_json(self, _prompt, schema, **_kwargs):
                    payload: object
                    if schema["$id"] == PREFLIGHT_SCHEMA["$id"]:
                        payload = preflight
                    elif schema["$id"] == OUTLINE_TREE_SCHEMA["$id"]:
                        payload = outline
                    elif schema["$id"] == CLAIM_EXTRACTION_SCHEMA["$id"]:
                        payload = claims
                    elif schema["$id"] == PLANNER_SCHEMA["$id"]:
                        payload = plan
                    else:
                        raise AssertionError(schema["$id"])
                    return ResponseResult(
                        payload=payload, raw_text=json.dumps(payload, ensure_ascii=False),
                        request_id=f"fixture-{schema['$id']}", time_to_first_byte=0.001,
                        duration_seconds=0.002,
                        usage=ProviderUsage(input_tokens=1, output_tokens=1, total_tokens=2, cached_input_tokens=0, reasoning_tokens=0),
                        finish_reason="stop",
                    )

            raw_image = BytesIO()
            Image.new("RGB", (64, 36), (17, 56, 92)).save(raw_image, format="PNG")
            image_bytes = raw_image.getvalue()
            image_requests: list[dict[str, object]] = []

            def fixture_image_provider(**kwargs):
                image_requests.append(kwargs)
                return {
                    "bytes": image_bytes,
                    "provider_model": GPT_IMAGE_MODEL,
                    "route": RESPONSES_IMAGE_GENERATION_ROUTE,
                    "request_id": f"fixture-image-{len(image_requests)}",
                }

            planning = PlanningService(
                settings=settings, store=store, artifacts=artifacts,
                client_factory=FixturePlanningClient,
            )
            image_service = ImageGenerationService(
                settings=settings, artifacts=artifacts, provider=fixture_image_provider,
            )
            events = EventRecorder(store, artifacts)
            supervisor = PipelineSupervisor(
                settings=settings, store=store, artifacts=artifacts, events=events,
                image_service=image_service, planning_service=planning,
            )
            try:
                supervisor._run_session(SESSION_ID, threading.Event())
                first_session = store.get_session(SESSION_ID)
                self.assertEqual(first_session["state"], "reviewing_images", msg=json.dumps(first_session, ensure_ascii=True, default=str))
                first_plan_row = store.get_plan(SESSION_ID)
                self.assertIsNotNone(first_plan_row)
                review_map_hash = str(first_plan_row["image_map_sha256"])
                review_images = store.list_images(SESSION_ID)
                review_image_set_hash = image_set_sha256(review_images)
                review_frame_evidence = [
                    {
                        "number": int(image["number"]),
                        "image_sha256": str(image["sha256"]),
                        "checks": {key: True for key in VISUAL_REVIEW_CHECK_KEYS},
                        "notes": f"Frame {int(image['number'])} inspected against the locked visual contract.",
                    }
                    for image in review_images
                ]
                store.upsert_visual_review(
                    SESSION_ID, image_map_sha256=review_map_hash, status="passed",
                    image_set_sha256=review_image_set_hash,
                    score=92, reviewer="deterministic acceptance", notes="All generated frames satisfy the locked fixture contract.",
                    checks={key: True for key in VISUAL_REVIEW_CHECK_KEYS},
                    frame_evidence=review_frame_evidence,
                    attestation="I inspected every committed frame and approve this exact image set for compilation.",
                )
                store.queue_after_visual_review(SESSION_ID, image_map_sha256=review_map_hash, image_set_sha256=review_image_set_hash)
                supervisor._run_session(SESSION_ID, threading.Event())
            finally:
                supervisor.stop()

            session = store.get_session(SESSION_ID)
            plan_row = store.get_plan(SESSION_ID)
            image_rows = store.list_images(SESSION_ID)
            compilation = store.get_compilation(SESSION_ID)
            self.assertEqual(session["state"], "completed", msg=json.dumps(session, ensure_ascii=True, default=str))
            committed_outline = artifacts.read_json(SESSION_ID, "outline.json")
            committed_plan = artifacts.read_json(SESSION_ID, "plan.md")
            image_map = artifacts.read_json(SESSION_ID, "images.json")
            validate_outline(
                committed_outline,
                duration_seconds=float(transcript["duration_seconds"]),
                segment_ids=[int(item["id"]) for item in transcript["segments"]],
                expected_language="hindi",
            )
            self.assertEqual(committed_plan["version"], 2)
            validate_image_map(
                image_map, session_id=SESSION_ID,
                duration_seconds=float(transcript["duration_seconds"]),
                require_image_hashes=True,
            )

            self.assertEqual(session["state"], "completed")
            self.assertEqual(plan_row["status"], "complete")
            self.assertEqual(plan_row["image_map_sha256"], review_map_hash)
            self.assertEqual(len(image_map["slides"]), 39)
            self.assertEqual(len(image_rows), 39)
            self.assertTrue(all(row["status"] == "complete" for row in image_rows))
            self.assertEqual(len(image_requests), 39)
            self.assertEqual(
                sorted(request["quality"] for request in image_requests),
                sorted("high" for _slide in image_map["slides"]),
            )
            for row in image_rows:
                artifact = artifacts.verify(SESSION_ID, row["image_path"], row["sha256"])
                self.assertGreater(artifact["bytes"], 0)
                with Image.open(artifacts.session_dir(SESSION_ID) / Path(*row["image_path"].split("/"))) as image:
                    self.assertEqual((image.width, image.height), (1536, 864))
            self.assertEqual(compilation["status"], "complete")
            self.assertTrue(artifacts.verify(SESSION_ID, "video.mp4", compilation["sha256"])["bytes"] > 0)
            event_pairs = [(event["stage"], event["kind"]) for event in store.events_after(SESSION_ID, 0, 100000)]
            self.assertLess(event_pairs.index(("planning", "stage1_committed")), event_pairs.index(("planning", "stage2_started")))
            self.assertLess(event_pairs.index(("planning", "stage2_started")), event_pairs.index(("planning", "committed")))
            self.assertLess(event_pairs.index(("planning", "committed")), event_pairs.index(("generating_images", "image_committed")))
            self.assertEqual(event_pairs[-1], ("pipeline", "completed"))
            self.assertIn(("reviewing_images", "visual_review_required"), event_pairs)
            self.assertIn(("reviewing_images", "visual_review_passed"), event_pairs)


if __name__ == "__main__":
    unittest.main()
