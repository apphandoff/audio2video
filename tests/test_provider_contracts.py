from __future__ import annotations

import base64
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from backend.artifact_store import ArtifactStore
from backend.audio_store import AudioStore
from backend.config import Settings
from backend.groq_transcription import (
    GroqProvider,
    GroqProviderError,
    check_provider,
    configured_groq_providers,
    language_request,
    transcribe_file,
)
from backend.openai_integration import (
    AuthSnapshot,
    GPT_IMAGE_MODEL,
    OPENAI_MODEL,
    OpenAINetworkError,
    OpenAIResponsesClient,
    OpenAIResponsesImageGenerator,
    ProviderUsage,
    RESPONSES_IMAGE_GENERATION_ROUTE,
    ResponseResult,
    openaimodels,
)
from backend.planning_service import (
    PLANNER_SYSTEM_PROMPT,
    PlanningService,
    build_claim_extraction_repair_prompt,
    build_plan_repair_prompt,
    canonicalize_outline_sections,
    _stage1_context_matches,
    _preflight_commit_matches,
    _raise_claim_stage_blocked,
    _stage2_failure_message,
    scoped_merge_claim_repair,
    scoped_merge_plan_repair,
    update_analysis_context,
    validation_issue_dicts,
)
from backend.render_contract import (
    COMMON_AVOID,
    CONSTRUCTION_DEFINITIONS,
    CONSTRUCTION_TYPES,
    IMAGE_GENERATION_SIZE,
    classify_full_scene_construction,
)
from backend.schemas import ClaimExtractionValidationError, OutlineValidationError, PlanValidationError, ValidationIssue
from backend.transcription_service import (
    CHUNK_SECONDS,
    _is_provider_instruction_echo,
    _read_live_state,
    transcribe_session,
)


class ProviderContractTest(unittest.TestCase):
    def test_empty_claim_keeps_exact_node_and_scoped_statement_field(self):
        from backend.schemas import validate_claim_extraction_partial
        for value in ("", "   ", None):
            with self.subTest(value=value):
                result, issues = validate_claim_extraction_partial(
                    {"version": 1, "transcript_language": "english", "claims": [
                        {"outline_node_id": "7.10", "source_segment_ids": [153], "statements": ["The book stays closed."]},
                        {"outline_node_id": "7.11", "source_segment_ids": [154], "statements": [value]},
                    ]}, outline_nodes={
                        "7.10": {"template": "full_scene", "source_segment_ids": [153]},
                        "7.11": {"template": "full_scene", "source_segment_ids": [154]},
                    }, segment_ids=[153,154], expected_language="english",
                )
                self.assertEqual(len(result["claims"]), 1)
                self.assertEqual((issues[0].node_id, issues[0].field, issues[0].path),
                                 ("7.11", "statements", "claims[1].statements"))

    def test_cinematic_native_candidate_is_saved_before_validation_and_reused(self) -> None:
        from backend.cinematic_storyboard import CinematicStoryboardLockService, CinematicStoryboardLockError
        from tests.test_cinematic_storyboard import _plan, _transcript
        with tempfile.TemporaryDirectory(prefix="a2v-lock-candidate-") as name:
            root = Path(name)
            from dataclasses import replace
            settings = replace(Settings.from_environment(root), output_dir=root / "output")
            artifacts = ArtifactStore(settings.output_dir)
            artifacts.create_session("ABCD1234")
            calls = []
            class ControlledClient:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def request_json(self, prompt, schema, **kwargs):
                    calls.append(prompt)
                    return ResponseResult(payload={"version": 0}, raw_text='{"version":0}', request_id="native-candidate-unit",
                                          time_to_first_byte=0.1, duration_seconds=0.2,
                                          usage=ProviderUsage(output_tokens=5), finish_reason="completed")
            service = CinematicStoryboardLockService(settings=settings, artifacts=artifacts,
                                                     image_service=object(), client_factory=ControlledClient)
            for _ in range(2):
                with self.assertRaisesRegex(CinematicStoryboardLockError, "wrong version"):
                    service.build(session_id="ABCD1234", transcript=_transcript(), plan=_plan(),
                                  transcript_hash="a" * 64, module_metadata={}, module_context="source-bound module",
                                  model=OPENAI_MODEL, reasoning_effort="medium")
            self.assertEqual(len(calls), 1)
            files = list((settings.output_dir / "ABCD1234" / "cinematic" / "lock-responses").glob("*.json"))
            self.assertEqual(len(files), 1)
            saved = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "candidate")
            self.assertEqual(saved["response"]["request_id"], "native-candidate-unit")
            self.assertEqual(saved["response"]["payload"], {"version": 0})

    def test_nested_metaphor_repair_preserves_other_slide_fields(self) -> None:
        previous = {"slides": [{"number": 1, "outline_node_id": "9.15", "scene_subject": "A real learner.",
                               "metaphor": {"name": "exam nerves", "visual_logic": "A glowing portal appears."}}]}
        candidate = {"slides": [{"number": 1, "outline_node_id": "9.15", "scene_subject": "Do not copy this unrelated change.",
                                "metaphor": {"name": "Do not change the name.", "visual_logic": "The learner's tense posture conveys nervousness."}}]}
        merged = scoped_merge_plan_repair(previous, candidate, {"node_id": "9.15", "field": "metaphor.visual_logic"})
        self.assertEqual(merged["slides"][0]["metaphor"]["visual_logic"], candidate["slides"][0]["metaphor"]["visual_logic"])
        self.assertEqual(merged["slides"][0]["metaphor"]["name"], "exam nerves")
        self.assertEqual(merged["slides"][0]["scene_subject"], "A real learner.")
        self.assertEqual(previous["slides"][0]["metaphor"]["visual_logic"], "A glowing portal appears.")

    def test_default_launcher_does_not_install_local_transcription_models(self) -> None:
        launcher = Path(__file__).resolve().parents[1] / "scripts" / "start-audio2video.ps1"
        source = launcher.read_text(encoding="utf-8")
        self.assertNotIn("backend.download_whisper_model", source)
        self.assertNotIn("backend.whisper_model", source)
        self.assertIn("-m', 'backend'", source)

    def test_plan_batches_survive_peer_disconnect_and_resume_without_regeneration(self) -> None:
        from tests.test_cinematic_storyboard import _slide
        from backend.schemas import validate_plan
        with tempfile.TemporaryDirectory(prefix="a2v-plan-network-") as name:
            root = Path(name)
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("TEST1234")
            transcript = {"version": 1, "language": "en", "duration_seconds": 85, "segments": [
                {"id": i, "start_seconds": i * 5, "end_seconds": (i + 1) * 5,
                 "text": "Ari handles the telescope."} for i in range(17)]}
            nodes = [{"id": f"1.{i + 1}", "template": "full_scene", "source_segment_ids": [i],
                      "start_seconds": i * 5, "end_seconds": (i + 1) * 5} for i in range(17)]
            outline = {"version": 1, "title": "Continuous observation", "transcript_language": "english",
                       "sections": [{"number": 1, "nodes": nodes}]}
            claims = {n["id"]: ["Ari handles the telescope."] for n in nodes}
            calls = []
            fail_second = True

            class ControlledClient:
                def __enter__(self): return self
                def __exit__(self, *args): return None
                def request_json(self, prompt, schema, **kwargs):
                    nonlocal fail_second
                    ids = schema["properties"]["slides"]["items"]["properties"]["outline_node_id"]["enum"]
                    calls.append(ids)
                    self_test.assertEqual(kwargs["max_attempts"], 1)
                    if fail_second and len(calls) == 2:
                        fail_second = False
                        raise OpenAINetworkError("OpenAI network connection failed.") from httpx.RemoteProtocolError(
                            "peer closed connection without sending complete message body (incomplete chunked read)")
                    slides = [_slide(int(key.split(".")[1]), (int(key.split(".")[1]) - 1) * 5,
                                     int(key.split(".")[1]) * 5, [int(key.split(".")[1]) - 1]) for key in ids]
                    payload = {"version": 2, "title": "Continuous observation", "transcript_language": "english",
                               "coverage_policy": {"mode": "continuous", "description": "Source-bound frames."}, "slides": slides}
                    return ResponseResult(payload, json.dumps(payload), f"controlled-{len(calls)}", 0.01,
                                          0.02, ProviderUsage(input_tokens=10, output_tokens=10), "stop")

            self_test = self
            settings = Settings.from_environment()
            service = PlanningService(settings=settings, store=AudioStore(root / "audio.sqlite3"),
                                      artifacts=artifacts, client_factory=ControlledClient)
            args = dict(session_id="TEST1234", transcript=transcript, outline=outline, custom_prompt="",
                        claims=claims, genre_module="cinematic-storyboard", model="gpt-6-luna", effort="high",
                        language="english", attempt=1, emit=lambda *args, **kwargs: None,
                        on_delta=lambda delta: None, cancel_event=None)
            with self.assertRaises(OpenAINetworkError) as failed:
                service._request_plan_batches(**args)
            self.assertIsInstance(failed.exception.__cause__, httpx.RemoteProtocolError)
            first_checkpoint = list(artifacts.session_dir("TEST1234").glob("plan-batches/*.json"))
            self.assertEqual(len(first_checkpoint), 1)
            saved_bytes = first_checkpoint[0].read_bytes()
            # A fresh service simulates process restart; durable bytes drive recovery.
            service = PlanningService(settings=settings, store=AudioStore(root / "audio.sqlite3"),
                                      artifacts=artifacts, client_factory=ControlledClient)
            plan, results = service._request_plan_batches(**{**args, "attempt": 2})
            self.assertEqual(calls, [[f"1.{n}" for n in range(1, 9)], [f"1.{n}" for n in range(9, 17)],
                                     [f"1.{n}" for n in range(9, 17)], ["1.17"]])
            self.assertEqual(first_checkpoint[0].read_bytes(), saved_bytes)
            self.assertEqual(results[0].request_id, "controlled-1")
            validated = validate_plan(plan, duration_seconds=85, segment_ids=range(17),
                                      expected_language="english", outline_nodes={n["id"]: n for n in nodes},
                                      genre="cinematic-storyboard", compile_image_prompts=False)
            self.assertEqual(len(validated["slides"]), 17)
            self.assertEqual([s["number"] for s in validated["slides"]], list(range(1, 18)))

    def test_plan_repair_requests_only_the_rejected_slide(self) -> None:
        from tests.test_cinematic_storyboard import _slide
        slides = [_slide(1, 0, 5, [0]), _slide(2, 5, 10, [1])]
        outline = {"version": 1, "title": "Observation", "sections": [{"number": 1, "nodes": [
            {"id": "1.1", "source_segment_ids": [0]}, {"id": "1.2", "source_segment_ids": [1]}]}]}
        transcript = {"version": 1, "language": "en", "duration_seconds": 10, "segments": [
            {"id": 0, "text": "Ari enters."}, {"id": 1, "text": "Ari observes."}]}
        error = PlanValidationError("Bad heading", issues=(ValidationIssue("1.2", "on_image_text.heading", "declarative heading required", "Why?"),))
        prompt = build_plan_repair_prompt(transcript, outline, "", {"version": 2, "slides": slides}, error,
                                         duration_seconds=10, transcript_language="english",
                                         claims={"1.1": ["Ari enters."], "1.2": ["Ari observes."]},
                                         genre_module="cinematic-storyboard")
        rejected = json.loads(prompt.split("<rejected_plan_data>\n")[1].split("\n</rejected_plan_data>")[0])
        self.assertEqual([s["outline_node_id"] for s in rejected["slides"]], ["1.2"])
        self.assertIn("HOST SCOPED REPAIR", prompt)

    def test_preflight_recovery_requires_matching_producing_request_and_bytes(self) -> None:
        context = {"actions": [
            {"type": "planning_request", "request_key": "original"},
            {"type": "outline_preflight_committed", "preflight_sha256": "bytes"},
            {"type": "planning_request", "request_key": "later"},
        ]}
        self.assertTrue(_preflight_commit_matches(context, request_key="original", artifact_sha256="bytes"))
        self.assertFalse(_preflight_commit_matches(context, request_key="later", artifact_sha256="bytes"))
        self.assertFalse(_preflight_commit_matches(context, request_key="original", artifact_sha256="changed"))

    def test_preflight_checkpoint_does_not_require_completed_outline(self) -> None:
        context = {
            "session": {"genre": "cinematic-storyboard", "genre_module": {"sha256": "module"}},
            "preflight_contract_sha256": "contract",
        }
        arguments = dict(genre_id="cinematic-storyboard", module_sha256="module", contract_sha256="contract")
        self.assertFalse(_stage1_context_matches(context, **arguments))
        self.assertTrue(_stage1_context_matches(context, contract_field="preflight_contract_sha256", **arguments))
        self.assertFalse(_stage1_context_matches(
            context, contract_field="preflight_contract_sha256",
            **dict(arguments, contract_sha256="changed"),
        ))

    def test_reordered_outline_sections_keep_declared_identity(self) -> None:
        preflight = [
            {"number": number, "title": str(number), "start_seconds": (number - 1) * 10,
             "end_seconds": number * 10}
            for number in range(1, 11)
        ]
        sections = [dict(section, nodes=[{"start_seconds": section["start_seconds"]}])
                    for section in preflight]
        reordered = [sections[8], *sections[:8], sections[9]]
        normalized, _ = canonicalize_outline_sections({"sections": reordered}, preflight)
        self.assertEqual(normalized["sections"], sections)
        self.assertEqual(reordered[0]["number"], 9)

    def test_account_catalog_allows_gpt6_luna_and_sunburst_capability(self) -> None:
        class CatalogServer:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def list_models(self, *, include_hidden: bool = False):
                return {"data": [{"id": "gpt-6-luna", "displayName": "GPT-6-Luna"}]}

            def provider_capabilities(self):
                return {"imageGeneration": True}

        with patch("backend.openai_integration.CodexAppServerSession", return_value=CatalogServer()):
            models = openaimodels()

        self.assertEqual([item["id"] for item in models], ["gpt-6-luna"])
        self.assertEqual(models[0]["imageGenerationModel"], "gpt-image-2.5-sunburst")
        self.assertTrue(models[0]["supportsImageGeneration"])

    def test_hindi_visible_exam_acronyms_are_transliterated(self) -> None:
        from backend.schemas import _validate_visible_language

        self.assertEqual(
            _validate_visible_language(
                "भारी प्रश्न-संग्रह को MPPSC और MPSI की तैयारी में बदला जा रहा है।",
                "hindi", "on_image_text.description",
            ),
            "भारी प्रश्न-संग्रह को एमपीपीएससी और एमपीएसआई की तैयारी में बदला जा रहा है।",
        )

    def test_full_scene_construction_reuses_supported_type_when_no_alternative_is_supported(self) -> None:
        result = classify_full_scene_construction(
            {
                "topic": "A local object",
                "narrative_purpose": "identify one concrete object",
                "scene_subject": "A ceramic cup rests on a wooden shelf.",
                "on_image_text": {"heading": "A cup", "key_points": ["The cup rests on the shelf."]},
            },
            prior_types=("focused_scene", "focused_scene", "focused_scene"),
        )

        self.assertEqual(result["type"], "focused_scene")
        self.assertIn("one identifiable", result["reason"])

    def test_every_full_scene_construction_type_has_a_definition(self) -> None:
        self.assertEqual(set(CONSTRUCTION_TYPES), set(CONSTRUCTION_DEFINITIONS))
        result = classify_full_scene_construction(
            {
                "topic": "Atmospheric altitude",
                "narrative_purpose": "locate the upper boundary",
                "scene_subject": "A vertical section through the atmosphere",
                "on_image_text": {
                    "heading": "The upper boundary",
                    "key_points": ["The measured boundary is 100 km above Earth."],
                },
            },
        )

        self.assertEqual(result["type"], "cross_section_axis")
        self.assertTrue(result["apparatus"])
        self.assertTrue(result["environment"])

    def test_scoped_plan_repair_preserves_unrelated_slides_and_metadata(self) -> None:
        previous = {
            "version": 2,
            "title": "Keep the lesson",
            "transcript_language": "hindi",
            "coverage_policy": {"mode": "continuous", "description": "keep"},
            "slides": [
                {"number": 1, "outline_node_id": "1.1", "topic": "पहला", "scene_subject": "पहला दृश्य", "diegetic_annotations": []},
                {"number": 2, "outline_node_id": "1.2", "topic": "दूसरा", "scene_subject": "दूसरा दृश्य", "diegetic_annotations": [
                    {"type": "labeled_arrow", "label": "पुराना", "detail": "पुराना विवरण"},
                    {"type": "boundary_line", "label": "सीमा", "detail": "स्थिर तथ्य"},
                ]},
                {"number": 3, "outline_node_id": "1.3", "topic": "तीसरा", "scene_subject": "तीसरा दृश्य", "diegetic_annotations": []},
            ],
        }
        candidate = {
            "version": 2,
            "title": "provider rewrote everything",
            "transcript_language": "english",
            "coverage_policy": {"mode": "hold_last", "description": "wrong"},
            "slides": [
                {"number": 99, "outline_node_id": "1.1", "topic": "बदला", "scene_subject": "बदला", "diegetic_annotations": []},
                {"number": 2, "outline_node_id": "1.2", "topic": "बदला दूसरा", "scene_subject": "बदला दृश्य", "diegetic_annotations": [
                    {"type": "labeled_arrow", "label": "नया", "detail": "नया विवरण"},
                    {"type": "boundary_line", "label": "नई सीमा", "detail": "नया स्थिर तथ्य"},
                ]},
                {"number": 3, "outline_node_id": "1.3", "topic": "बदला तीसरा", "scene_subject": "बदला तीसरा", "diegetic_annotations": []},
            ],
        }
        issue = ValidationIssue("1.2", "diegetic_annotations[2]", "label must use Devanagari", candidate["slides"][1]["diegetic_annotations"][1])

        merged = scoped_merge_plan_repair(previous, candidate, issue)

        self.assertEqual(merged["version"], previous["version"])
        self.assertEqual(merged["title"], previous["title"])
        self.assertEqual(merged["transcript_language"], previous["transcript_language"])
        self.assertEqual(merged["coverage_policy"], previous["coverage_policy"])
        self.assertEqual(merged["slides"][0], previous["slides"][0])
        self.assertEqual(merged["slides"][2], previous["slides"][2])
        self.assertEqual(merged["slides"][1]["topic"], previous["slides"][1]["topic"])
        self.assertEqual(merged["slides"][1]["scene_subject"], previous["slides"][1]["scene_subject"])
        self.assertEqual(merged["slides"][1]["diegetic_annotations"][0], previous["slides"][1]["diegetic_annotations"][0])
        self.assertEqual(merged["slides"][1]["diegetic_annotations"][1], candidate["slides"][1]["diegetic_annotations"][1])

    def test_explicit_plan_issue_path_is_not_overwritten_by_rule_words(self) -> None:
        error = PlanValidationError(
            "Slide 1.2 diegetic_annotations failed the visual contract: claims need a measured value.",
            issues=(ValidationIssue("1.2", "diegetic_annotations", "claims need a measured value", []),),
        )
        self.assertEqual(validation_issue_dicts(error, {})[0]["field"], "diegetic_annotations")

    def test_visible_text_failure_routes_the_repair_to_its_slide_field(self) -> None:
        from backend.schemas import _validate_visible_language

        previous = {
            "title": "Keep the story",
            "slides": [
                {"number": 8, "outline_node_id": "2.5", "on_image_text": {"heading": "Keep this"}},
                {"number": 9, "outline_node_id": "2.6", "on_image_text": {
                    "heading": "What changed?", "key_points": ["Keep the fact"]}},
            ],
        }
        candidate = {
            "title": "Do not accept this title",
            "slides": [
                {"number": 8, "outline_node_id": "2.5", "on_image_text": {"heading": "Do not accept this"}},
                {"number": 9, "outline_node_id": "2.6", "on_image_text": {
                    "heading": "The response changed", "key_points": ["Do not accept this fact"]}},
            ],
        }
        with self.assertRaises(PlanValidationError) as raised:
            _validate_visible_language("What changed?", "english", "slide 9 on_image_text.heading")
        issue = validation_issue_dicts(raised.exception, previous)[0]
        self.assertEqual(issue["node_id"], "9")
        self.assertEqual(issue["field"], "on_image_text.heading")
        merged = scoped_merge_plan_repair(previous, candidate, issue)
        self.assertEqual(merged["slides"][1]["on_image_text"]["heading"], "The response changed")
        self.assertEqual(merged["slides"][1]["on_image_text"]["key_points"], ["Keep the fact"])
        self.assertEqual(merged["slides"][0], previous["slides"][0])
        self.assertEqual(merged["title"], previous["title"])

    def test_visible_text_failures_keep_their_context_for_all_text_fields(self) -> None:
        from backend.schemas import _validate_visible_language

        for field, expected in (
            ("on_image_text.heading", "on_image_text.heading"),
            ("on_image_text.description", "on_image_text.description"),
            ("on_image_text.key_point", "key_points"),
            ("keyword", "keywords"),
        ):
            for text, language in (("What changed?", "english"), ("अन्य भाषा", "english"), ("Wrong script", "hindi")):
                with self.subTest(field=field, language=language, text=text):
                    with self.assertRaises(PlanValidationError) as raised:
                        _validate_visible_language(text, language, f"slide 2.6 {field}")
                    issue = validation_issue_dicts(raised.exception, {})[0]
                    self.assertEqual((issue["node_id"], issue["field"]), ("2.6", expected))

    def test_scoped_claim_repair_preserves_unrelated_claims_byte_for_byte(self) -> None:
        previous = {
            "version": 1,
            "transcript_language": "english",
            "claims": [
                {"outline_node_id": "1.1", "source_segment_ids": [0], "statements": ["Keep this", "Also keep this"]},
                {"outline_node_id": "1.2", "source_segment_ids": [1], "statements": ["Repair this", "Second repair fact"]},
            ],
        }
        candidate = {
            "version": 1,
            "transcript_language": "hindi",
            "claims": [
                {"outline_node_id": "1.1", "source_segment_ids": [99], "statements": ["Do not accept this", "Do not accept this either"]},
                {"outline_node_id": "1.2", "source_segment_ids": [1], "statements": ["Repaired fact", "Second repaired fact"]},
            ],
        }
        issue = ValidationIssue(
            "1.2", "statements", "unsupported absolute", ["Repair this"],
            path="claims[1].statements", claim_index=1,
        )
        merged = scoped_merge_claim_repair(previous, candidate, issue)
        self.assertEqual(merged["version"], previous["version"])
        self.assertEqual(merged["transcript_language"], previous["transcript_language"])
        self.assertEqual(merged["claims"][0], previous["claims"][0])
        self.assertEqual(merged["claims"][1]["source_segment_ids"], previous["claims"][1]["source_segment_ids"])
        self.assertEqual(merged["claims"][1]["statements"], candidate["claims"][1]["statements"])

    def test_claim_repair_context_contains_only_the_rejected_node(self) -> None:
        transcript = {"version": 1, "language": "en", "duration_seconds": 10,
                      "segments": [{"id": 1, "text": "First source."},
                                   {"id": 2, "text": "Second source."}]}
        outline = {"version": 1, "transcript_language": "english", "sections": [{
            "number": 1, "nodes": [
                {"id": "1.1", "source_segment_ids": [1], "template": "full_scene"},
                {"id": "1.2", "source_segment_ids": [2], "template": "full_scene"},
            ]}]}
        previous = {"version": 1, "transcript_language": "english", "claims": [
            {"outline_node_id": "1.1", "source_segment_ids": [1], "statements": ["First fact."]},
            {"outline_node_id": "1.2", "source_segment_ids": [2], "statements": []},
        ]}
        issue = ValidationIssue("1.2", "statements", "must contain a source-backed fact", [])
        prompt = build_claim_extraction_repair_prompt(
            transcript, outline, previous, "empty statements", duration_seconds=10,
            transcript_language="english", target_issue=issue,
        )
        def block(tag):
            return json.loads(prompt.split(f"<{tag}>\n", 1)[1].split(f"\n</{tag}>", 1)[0])
        self.assertEqual([n["id"] for s in block("committed_outline_data")["sections"]
                          for n in s["nodes"]], ["1.2"])
        self.assertEqual([s["id"] for s in block("transcript_data")["segments"]], [2])
        self.assertEqual([c["outline_node_id"] for c in block("rejected_claims_data")["claims"]], ["1.2"])
        merged = scoped_merge_claim_repair(previous, {
            "version": 1, "transcript_language": "english", "claims": [{
                "outline_node_id": "1.2", "source_segment_ids": [2], "statements": ["Second fact."],
            }],
        }, issue)
        self.assertEqual(merged["claims"][0], previous["claims"][0])
        self.assertEqual(merged["claims"][1]["statements"], ["Second fact."])
        self.assertEqual(len(outline["sections"][0]["nodes"]), 2)

    def test_keyword_validation_feedback_identifies_the_offending_keyword_field(self) -> None:
        payload = {
            "slides": [{
                "number": 20,
                "outline_node_id": "3.2",
                "on_image_text": {
                    "heading": "Vayumandal ki parat",
                    "key_points": ["Temperature inversion ka matlab samjho."],
                    "keywords": ["weather highway"],
                },
            }],
        }
        issues = validation_issue_dicts(
            "Slide 20 keywords must be selected from its exact heading or key points.",
            payload,
        )
        self.assertEqual(issues[0]["node_id"], "20")
        self.assertEqual(issues[0]["field"], "keywords")
        self.assertEqual(issues[0]["offending_text"], ["weather highway"])

    def test_claim_terminal_error_uses_the_last_validator_issue(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-claim-terminal-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            issue = {
                "node_id": "2.5",
                "field": "statements",
                "rule": "the source-backed statement failed the literal validator",
                "offending_text": ["unsupported wording"],
                "attempt": 3,
            }
            with self.assertRaises(ClaimExtractionValidationError) as raised:
                _raise_claim_stage_blocked(
                    artifacts,
                    "ABCD1234",
                    error=ValueError("stale provider text mentioned node 9.1"),
                    payload={"node_id": "9.1"},
                    repair_attempts=3,
                    issues=[issue],
                    last_validator_attempt=3,
                )
            self.assertIn("2.5", str(raised.exception))
            self.assertNotIn("9.1", str(raised.exception))
            context = artifacts.read_json("ABCD1234", "analysis_context.json")

            raw_outline = artifacts.read_json("ABCD1234", "outline-response-attempt-1-0.json")
            rejected_outline = artifacts.read_json("ABCD1234", "outline-rejected-attempt-1-0.json")
            self.assertIsInstance(raw_outline["payload"], dict)
            self.assertEqual(raw_outline["request_id"], "request-2")
            self.assertTrue(rejected_outline["issues"])
            self.assertEqual(context["pipeline"]["issues"], [issue])
            self.assertEqual(context["actions"][-1]["issues"], [issue])

    def test_structured_null_issue_never_infers_a_stale_node_from_error_text(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-claim-provenance-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            error = ClaimExtractionValidationError(
                "stale provider text mentioned node 9.1",
                issues=(ValidationIssue(
                    None, "document", "claim document was not a valid object", {"version": 0},
                ),),
            )
            with self.assertRaises(ClaimExtractionValidationError) as raised:
                _raise_claim_stage_blocked(
                    artifacts, "ABCD1234", error=error, payload={"node_id": "9.1"},
                    repair_attempts=3,
                )
            self.assertNotIn("9.1", str(raised.exception))
            context = artifacts.read_json("ABCD1234", "analysis_context.json")
            self.assertIsNone(context["pipeline"]["last_validator_output"]["node_id"])
            self.assertEqual(context["pipeline"]["last_validator_output"]["field"], "document")

    def test_stage2_terminal_error_uses_the_last_validator_issue(self) -> None:
        offending = "ओजोन अणु UV ऊर्जा को अवशोषित करते हैं।"
        message = _stage2_failure_message(
            ValueError("stale provider text mentioned Slide 9.1"),
            [{
                "node_id": "2.4",
                "field": "diegetic_annotations[1]",
                "rule": "slide 2.4 annotation label must use Devanagari",
                "offending_text": offending,
            }],
            repair_attempts=3,
        )
        self.assertIn("2.4", message)
        self.assertIn("diegetic_annotations[1]", message)
        self.assertIn(offending, message)
        self.assertNotIn("9.1", message)

    def test_numbered_keys_are_discovered_and_language_is_explicit(self) -> None:
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY1": "key-one",
                "GROQ_API_KEY_2": "key-two",
                "GROQ_API_KEY3": "key-one",
                "GROQ_TRANSCRIPTION_MODEL": "whisper-large-v3-turbo",
            },
            clear=True,
        ):
            providers = configured_groq_providers()

        self.assertEqual([provider.id for provider in providers], ["groq-1", "groq-2"])
        self.assertEqual([provider.env_name for provider in providers], ["GROQ_API_KEY1", "GROQ_API_KEY_2"])
        self.assertEqual(language_request("hindi")[0], "hi")
        self.assertEqual(language_request("english")[0], "en")
        with self.assertRaises(ValueError):
            language_request("mixed")

    def test_provider_probe_requires_the_configured_model_and_returns_headers(self) -> None:
        provider = GroqProvider(
            id="groq-1", label="Groq 1", env_name="GROQ_API_KEY1",
            api_key="key-one", model="whisper-large-v3-turbo",
        )

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/openai/v1/models/whisper-large-v3-turbo")
            self.assertEqual(request.headers["authorization"], "Bearer key-one")
            return httpx.Response(
                200,
                headers={
                    "x-ratelimit-limit-requests": "100",
                    "x-ratelimit-remaining-requests": "99",
                    "x-ratelimit-limit-tokens": "10000",
                    "x-ratelimit-remaining-tokens": "9000",
                    "x-ratelimit-limit-audio-seconds": "7200",
                    "x-ratelimit-remaining-audio-seconds": "7190",
                },
                json={"id": "whisper-large-v3-turbo", "object": "model"},
            )

        with patch(
            "backend.groq_transcription._http_client",
            lambda _timeout: httpx.Client(transport=httpx.MockTransport(handler)),
        ):
            result = check_provider(provider)

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["limits"]["remainingRequests"], "99")
        self.assertEqual(result["limits"]["remainingTokens"], "9000")
        self.assertEqual(result["limits"]["remainingAudioSeconds"], "7190")
        self.assertEqual(result["quotaSource"], "response_headers")
        self.assertEqual(result["streamingMode"], "chunked_events")

    def test_transcription_request_hardcodes_language_and_uses_chunk_stream_contract(self) -> None:
        provider = GroqProvider(
            id="groq-1", label="Groq 1", env_name="GROQ_API_KEY1",
            api_key="key-one", model="whisper-large-v3",
        )

        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            audio = Path(name) / "chunk.flac"
            audio.write_bytes(b"not-real-audio-but-a-file")

            def handler(request: httpx.Request) -> httpx.Response:
                body = request.content
                self.assertEqual(request.url.path, "/openai/v1/audio/transcriptions")
                self.assertEqual(request.headers["authorization"], "Bearer key-one")
                self.assertIn(b'name="language"\r\n\r\nhi', body)
                self.assertIn(b'name="model"\r\n\r\nwhisper-large-v3', body)
                self.assertEqual(body.count(b'name="timestamp_granularities[]"'), 1)
                self.assertIn(b'\r\n\r\nsegment', body)
                self.assertNotIn(b'\r\n\r\nword', body)
                self.assertNotIn(b'name="stream"', body)
                return httpx.Response(
                    200,
                    headers={"x-request-id": "req-groq-1"},
                    json={
                        "text": "namaste",
                        "segments": [{"start": 0, "end": 1, "text": "namaste"}],
                        "words": [{"word": "namaste", "start": 0.1, "end": 0.8}],
                    },
                )

            with patch(
                "backend.groq_transcription._http_client",
                lambda _timeout: httpx.Client(transport=httpx.MockTransport(handler)),
            ):
                result = transcribe_file(
                    provider, audio, language="hindi",
                    prompt=language_request("hindi")[1],
                )

        self.assertEqual(result["language"], "hi")
        self.assertEqual(result["request_id"], "req-groq-1")
        self.assertEqual(result["streaming_mode"], "chunked_events")
        self.assertEqual(
            result["segments"][0]["words"],
            [],
        )
        self.assertEqual(result["timing_granularity"], "segment")
        self.assertEqual(result["segments"][0]["timing_granularity"], "segment")

    def test_resume_discards_only_uncommitted_live_segments(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            artifacts.write_json("ABCD1234", "transcript.live.json", {
                "version": 1,
                "duration_seconds": CHUNK_SECONDS * 2,
                "completed_until_seconds": CHUNK_SECONDS * 2,
                "completed_chunks": 1,
                "segments": [
                    {"id": 0, "start": 1, "end": 2, "text": "committed"},
                    {"id": 1, "start": CHUNK_SECONDS + 1, "end": CHUNK_SECONDS + 2, "text": "uncommitted"},
                ],
            })
            segments, _completed, completed_chunks, _attempts = _read_live_state(
                artifacts, "ABCD1234", CHUNK_SECONDS * 2,
            )

        self.assertEqual(completed_chunks, 1)
        self.assertEqual([segment["text"] for segment in segments], ["committed"])
        self.assertEqual(segments[0]["id"], 0)

    def test_retry_attempt_ignores_stale_live_and_final_transcript_artifacts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            stale = {
                "version": 1,
                "session_id": "ABCD1234",
                "attempt": 1,
                "source_sha256": "a" * 64,
                "duration_seconds": 2.0,
                "completed_until_seconds": 2.0,
                "completed_chunks": 1,
                "segments": [{"id": 0, "start": 0, "end": 1, "text": "stale"}],
            }
            artifacts.write_json("ABCD1234", "transcript.live.json", stale)
            artifacts.write_json("ABCD1234", "transcript.json", stale)
            segments, completed, completed_chunks, attempts = _read_live_state(
                artifacts,
                "ABCD1234",
                2.0,
                expected_attempt=2,
                expected_source_sha256="a" * 64,
            )

        self.assertEqual(segments, [])
        self.assertEqual(completed, 0.0)
        self.assertEqual(completed_chunks, 0)
        self.assertEqual(attempts, [])

    def test_provider_failure_switches_on_the_same_uncommitted_chunk(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            providers = [
                GroqProvider("groq-1", "Groq 1", "GROQ_API_KEY1", "key-one", "model"),
                GroqProvider("groq-2", "Groq 2", "GROQ_API_KEY2", "key-two", "model"),
            ]
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
                transcription_provider_order=[provider.id for provider in providers],
            )
            source = root / "input.wav"
            source.write_bytes(b"audio")
            calls: list[str] = []
            events: list[tuple[str, dict[str, object]]] = []

            def fake_transcribe(provider, *_args, **_kwargs):
                calls.append(provider.id)
                if provider.id == "groq-1":
                    raise GroqProviderError(
                        "limited", code="rate_limited", provider_id=provider.id,
                    )
                return {
                    "text": "hello",
                    "segments": [{"start": 0, "end": 0.8, "text": "hello"}],
                    "limits": {},
                }

            with patch("backend.transcription_service.configured_groq_providers", return_value=providers), \
                 patch("backend.transcription_service._write_chunk"), \
                 patch("backend.transcription_service.transcribe_file", side_effect=fake_transcribe):
                result = transcribe_session(
                    session_id="ABCD1234", audio_path=source, duration_seconds=1.0,
                    attempt=1, settings=settings, store=store, artifacts=artifacts,
                    emit=lambda _stage, kind, **payload: events.append((kind, payload)),
                    language="english", provider_order=[provider.id for provider in providers],
                )

        self.assertEqual(calls, ["groq-1", "groq-2"])
        self.assertEqual(result.provider, "groq-2")
        self.assertEqual(result.transcript["segments"][0]["text"], "hello")
        self.assertTrue(any(kind == "provider_failed" and payload["provider"] == "groq-1" for kind, payload in events))
        self.assertTrue(any(kind == "chunk_committed" and payload["provider"] == "groq-2" for kind, payload in events))

    def test_instruction_echo_rejects_the_chunk_and_falls_back_to_the_next_provider(self) -> None:
        self.assertTrue(_is_provider_instruction_echo("Do not translate."))
        self.assertFalse(_is_provider_instruction_echo("Please do not translate the title."))

        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            providers = [
                GroqProvider("groq-1", "Groq 1", "GROQ_API_KEY1", "key-one", "model"),
                GroqProvider("groq-2", "Groq 2", "GROQ_API_KEY2", "key-two", "model"),
            ]
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
                transcription_provider_order=[provider.id for provider in providers],
            )
            source = root / "input.wav"
            source.write_bytes(b"audio")
            calls: list[str] = []
            events: list[tuple[str, dict[str, object]]] = []

            def fake_transcribe(provider, *_args, **_kwargs):
                calls.append(provider.id)
                if provider.id == "groq-1":
                    return {
                        "text": "Do not translate.",
                        "segments": [{"start": 0, "end": 0.8, "text": "Do not translate."}],
                        "limits": {},
                    }
                return {
                    "text": "hello",
                    "segments": [{"start": 0, "end": 0.8, "text": "hello"}],
                    "limits": {},
                }

            with patch("backend.transcription_service.configured_groq_providers", return_value=providers), \
                 patch("backend.transcription_service._write_chunk"), \
                 patch("backend.transcription_service.transcribe_file", side_effect=fake_transcribe):
                result = transcribe_session(
                    session_id="ABCD1234", audio_path=source, duration_seconds=1.0,
                    attempt=1, settings=settings, store=store, artifacts=artifacts,
                    emit=lambda _stage, kind, **payload: events.append((kind, payload)),
                    language="english", provider_order=[provider.id for provider in providers],
                )

        self.assertEqual(calls, ["groq-1", "groq-2"])
        self.assertEqual(result.provider, "groq-2")
        self.assertEqual(result.transcript["segments"][0]["text"], "hello")
        self.assertTrue(any(
            kind == "provider_failed"
            and payload["provider"] == "groq-1"
            and payload["error_code"] == "invalid_transcript"
            for kind, payload in events
        ))

    def test_provider_failure_on_later_chunk_does_not_replay_committed_chunks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            providers = [
                GroqProvider("groq-1", "Groq 1", "GROQ_API_KEY1", "key-one", "model"),
                GroqProvider("groq-2", "Groq 2", "GROQ_API_KEY2", "key-two", "model"),
            ]
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
                transcription_provider_order=[provider.id for provider in providers],
            )
            source = root / "input.wav"
            source.write_bytes(b"audio")
            calls: list[str] = []

            def fake_transcribe(provider, *_args, **_kwargs):
                calls.append(provider.id)
                if provider.id == "groq-1" and calls.count("groq-1") == 2:
                    raise GroqProviderError("limited", code="rate_limited", provider_id=provider.id)
                return {
                    "text": provider.id,
                    "segments": [{"start": 0.0, "end": 0.8, "text": provider.id}],
                    "limits": {},
                }

            with patch("backend.transcription_service.configured_groq_providers", return_value=providers), \
                 patch("backend.transcription_service._write_chunk"), \
                 patch("backend.transcription_service.transcribe_file", side_effect=fake_transcribe):
                result = transcribe_session(
                    session_id="ABCD1234", audio_path=source, duration_seconds=CHUNK_SECONDS * 2 + 1,
                    attempt=1, settings=settings, store=store, artifacts=artifacts,
                    emit=lambda *_args, **_payload: None,
                    language="english", provider_order=[provider.id for provider in providers],
                )

        self.assertEqual(calls, ["groq-1", "groq-1", "groq-2", "groq-2"])
        self.assertEqual(result.provider, "groq-2")
        self.assertEqual(len(result.transcript["segments"]), 3)

    def test_analysis_context_keeps_prompts_artifacts_and_next_actions(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-provider-test-") as name:
            artifacts = ArtifactStore(Path(name) / "output")
            artifacts.create_session("ABCD1234")
            update_analysis_context(
                artifacts, "ABCD1234",
                action={"type": "plan_committed", "plan_sha256": "p" * 64},
                updates={"artifacts": {"plan": "plan.md", "image_map": "images.json"}},
            )
            update_analysis_context(
                artifacts, "ABCD1234",
                action={"type": "image_committed", "slide_number": 1},
                updates={
                    "image_request": {
                        "slide_number": 1,
                        "image_prompt": "A documentary landscape",
                        "negative_prompt": "portrait",
                        "status": "complete",
                        "image_path": "images/001.png",
                    },
                    "generated_images": [{"slide_number": 1, "path": "images/001.png", "sha256": "i" * 64}],
                    "artifacts": {"images": ["images/001.png"]},
                },
            )
            context = artifacts.read_json("ABCD1234", "analysis_context.json")

        self.assertEqual(context["system_instructions"], PLANNER_SYSTEM_PROMPT)
        self.assertIn("STAGE 1", context["system_instructions"])
        self.assertIn("outline_preflight_schema", context["tools"])
        self.assertIn("transcript_outline_schema", context["tools"])
        self.assertIn("image_generation", context["tools"])
        self.assertEqual(context["tool_contracts"]["image_generation"]["type"], "image_generation")
        self.assertEqual(context["tool_contracts"]["image_generation"]["size"], "1536x864")
        self.assertNotIn("quality", context["tool_contracts"]["image_generation"])
        self.assertEqual(
            context["tool_contracts"]["image_generation"]["quality_by_template"],
            {"split_teach": "high", "full_scene": "high", "hero": "high"},
        )
        self.assertEqual(context["tool_contracts"]["structured_plan_schema"]["schema"]["$id"], "audio2video_plan")
        self.assertTrue(context["next_actions"])
        self.assertEqual(context["artifacts"]["plan"], "plan.md")
        self.assertEqual(context["artifacts"]["images"], ["images/001.png"])
        self.assertEqual(context["image_requests"][0]["image_prompt"], "A documentary landscape")
        self.assertEqual(context["image_requests"][0]["image_path"], "images/001.png")
        self.assertEqual(context["generated_images"][0]["sha256"], "i" * 64)

    def test_planning_runs_outline_before_slide_design_and_removes_overlays(self) -> None:
        outline = {
            "version": 1,
            "title": "How rain forms",
            "transcript_language": "english",
            "preflight": [{"number": 1, "title": "The water cycle", "start_seconds": 0, "end_seconds": 3, "planned_nodes": ["Water rises", "Clouds form", "Rain returns"]}],
            "sections": [{
                "number": 1,
                "title": "The water cycle",
                "start_seconds": 0,
                "end_seconds": 3,
                "nodes": [
                    {"id": "1.1", "title": "Water rises", "start_seconds": 0, "end_seconds": 1, "narrative_role": "hook", "key_points": ["Sunlight heats surface water", "Warm water begins to rise"], "speaker_note": "", "template": "hero", "source_segment_ids": [0]},
                    {"id": "1.2", "title": "Clouds form", "start_seconds": 1, "end_seconds": 2, "narrative_role": "mechanism", "key_points": ["Cooling vapor condenses", "Cloud droplets form together"], "speaker_note": "Remember: cooling causes condensation", "template": "split_teach", "source_segment_ids": [1]},
                    {"id": "1.3", "title": "Rain returns", "start_seconds": 2, "end_seconds": 3, "narrative_role": "closing", "key_points": ["Heavy droplets fall as rain", "Water returns to the lake"], "speaker_note": "", "template": "hero", "source_segment_ids": [2]},
                ],
            }],
        }
        plan = {
            "version": 2,
            "title": "The water cycle",
            "transcript_language": "english",
            "coverage_policy": {"mode": "continuous", "description": "Each tree node covers its exact interval."},
            "slides": [
                {"number": 1, "outline_node_id": "1.1", "start_seconds": 0, "end_seconds": 1, "topic": "Water rises", "narrative_purpose": "Open the lesson", "template": "hero", "on_image_text": {"heading": "The Water Cycle", "key_points": [], "keywords": [], "bullet_icon_concepts": [], "speaker_note": ""}, "scene_subject": "A wide opening view of a lake, sun, clouds, and rain in one coherent cycle", "metaphor": {"name": "connected water loop", "visual_logic": "A continuous loop physically connects lake, vapor, clouds, and rain."}, "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []}, "text_box_region": "lower center focal area", "source_segment_ids": [0]},
                {"number": 2, "outline_node_id": "1.2", "start_seconds": 1, "end_seconds": 2, "topic": "Clouds form", "narrative_purpose": "Teach condensation", "template": "split_teach", "on_image_text": {"heading": "Condensation", "key_points": ["Cooling vapor condenses", "Cloud droplets form together"], "keywords": ["condenses", "droplets"], "bullet_icon_concepts": [], "speaker_note": "Remember: cooling causes condensation"}, "scene_subject": "A clear process diagram of warm vapor rising, cooling, and forming cloud droplets", "metaphor": {"name": "cooling staircase", "visual_logic": "Vapor climbs a physical staircase into cooler air and changes into droplets."}, "diegetic_annotations": [], "embedded_artifact": {"kind": "sequence", "items": [{"label": "Warm vapor", "icon_concept": "rising vapor", "order": 1}, {"label": "Cloud droplets", "icon_concept": "clustered droplets", "order": 2}]}, "text_box_region": "left text panel", "source_segment_ids": [1]},
                {"number": 3, "outline_node_id": "1.3", "start_seconds": 2, "end_seconds": 3, "topic": "Rain returns", "narrative_purpose": "Close with the complete cycle", "template": "hero", "on_image_text": {"heading": "Water Returns", "key_points": [], "keywords": [], "bullet_icon_concepts": [], "speaker_note": ""}, "scene_subject": "A wide closing synthesis of rain returning water to the same lake", "metaphor": {"name": "returning loop", "visual_logic": "Rain completes the physical loop by returning to the starting lake."}, "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []}, "text_box_region": "lower center focal area", "source_segment_ids": [2]},
            ],
        }
        preflight = {
            "version": 1,
            "title": outline["title"],
            "transcript_language": outline["transcript_language"],
            "sections": outline["preflight"],
        }
        tree = {key: value for key, value in outline.items() if key != "preflight"}
        claims = {
            "version": 1,
            "transcript_language": "english",
            "claims": [
                {"outline_node_id": "1.1", "source_segment_ids": [0], "statements": []},
                {"outline_node_id": "1.2", "source_segment_ids": [1], "statements": ["Cooling vapor condenses", "Cloud droplets form together"]},
                {"outline_node_id": "1.3", "source_segment_ids": [2], "statements": []},
            ],
        }
        rejected_tree = json.loads(json.dumps(tree, ensure_ascii=False))
        rejected_tree["sections"][0]["nodes"][1]["narrative_role"] = "invented_role"
        rejected_plan = json.loads(json.dumps(plan, ensure_ascii=False))
        rejected_plan["slides"][1]["scene_subject"] = "An invented energy beam crossing the process text"
        responses = [preflight, rejected_tree, tree, claims, rejected_plan, plan]
        calls: list[str] = []

        class FakePlanningClient:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def request_json(self, _prompt, schema, *, on_delta=None, **_kwargs):
                calls.append(schema["$id"])
                if on_delta is not None:
                    for _ in range(100):
                        on_delta('{"version":')
                payload = responses.pop(0)
                return ResponseResult(
                    payload=payload,
                    raw_text=json.dumps(payload),
                    request_id=f"request-{len(calls)}",
                    time_to_first_byte=0.01,
                    duration_seconds=0.02,
                    usage=ProviderUsage(input_tokens=10, output_tokens=10, total_tokens=20, cached_input_tokens=0, reasoning_tokens=0),
                    finish_reason="stop",
                )

        with tempfile.TemporaryDirectory(prefix="a2v-plan-contract-") as name:
            root = Path(name)
            (root / "modules").mkdir()
            shutil.copytree(
                Path(__file__).resolve().parents[1] / "modules" / "education",
                root / "modules" / "education",
            )
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="lesson.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
            )
            store.update_hashes("ABCD1234", transcript_sha256="a" * 64)
            session = store.get_session("ABCD1234")
            transcript = {
                "version": 1,
                "language": "en",
                "duration_seconds": 3.0,
                "segments": [
                    {"id": 0, "start_seconds": 0, "end_seconds": 1, "text": "Water rises", "words": []},
                    {"id": 1, "start_seconds": 1, "end_seconds": 2, "text": "Clouds form", "words": []},
                    {"id": 2, "start_seconds": 2, "end_seconds": 3, "text": "Rain returns", "words": []},
                ],
            }
            service = PlanningService(
                settings=Settings.from_environment(root), store=store, artifacts=artifacts,
                client_factory=FakePlanningClient,
            )
            emitted: list[tuple[str, str]] = []
            result = service.run(
                session=session, transcript=transcript, attempt=1,
                emit=lambda stage, kind, **_kwargs: emitted.append((stage, kind)),
            )
            image_map = artifacts.read_json("ABCD1234", "images.json")
            claim_checkpoints = list(artifacts.session_dir("ABCD1234").glob("claim-responses/*.json"))
            self.assertEqual(len(claim_checkpoints), 1)
            saved_claim = json.loads(claim_checkpoints[0].read_text(encoding="utf-8"))
            self.assertEqual(saved_claim["response"]["payload"], claims)
            self.assertEqual(saved_claim["response"]["request_id"], "request-4")
            plan_document = artifacts.read_json("ABCD1234", "plan.md")
            context = artifacts.read_json("ABCD1234", "analysis_context.json")
            self.assertEqual(plan_document["version"], 2)
            self.assertTrue(plan_document["slides"])
            self.assertRegex(plan_document["claim_extraction_sha256"], r"^[0-9a-f]{64}$")
            self.assertFalse(artifacts.exists("ABCD1234", "slide-plan.live.md"))

        self.assertEqual(calls, ["audio2video_outline_preflight", "audio2video_transcript_tree", "audio2video_transcript_tree", "audio2video_claim_extraction", "audio2video_plan", "audio2video_plan"])
        self.assertEqual(sum(kind == "plan_delta" for _stage, kind in emitted), 4)
        self.assertIn(("planning", "validation_retry"), emitted)
        self.assertIn(("planning", "validation_scoped_merge"), emitted)
        self.assertEqual(result["version"], 2)
        self.assertEqual(image_map["version"], 2)
        self.assertNotIn("overlay", image_map["slides"][1])
        self.assertIn("Cooling vapor condenses", image_map["slides"][1]["image_prompt"])
        self.assertEqual(image_map["claim_extraction"], "claim-extraction.json")
        self.assertEqual(image_map["claim_extraction_sha256"], plan_document["claim_extraction_sha256"])
        self.assertEqual(image_map["slides"][1]["claim_statements"], ["Cooling vapor condenses", "Cloud droplets form together"])
        self.assertEqual(context["artifacts"]["outline_preflight"], "outline-preflight.json")
        self.assertEqual(context["artifacts"]["transcript_outline"], "outline.json")
        event_kinds = [kind for _stage, kind in emitted]
        self.assertLess(event_kinds.index("stage1_committed"), event_kinds.index("stage2_started"))
        self.assertLess(event_kinds.index("stage2_started"), event_kinds.index("committed"))

    def test_claim_exhaustion_quarantines_one_node_and_commits_stage2_for_the_rest(self) -> None:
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
                    {"id": "1.1", "title": "Open", "start_seconds": 0, "end_seconds": 1, "narrative_role": "hook", "key_points": ["Opening fact", "Opening context"], "speaker_note": "", "template": "hero", "source_segment_ids": [0]},
                    {"id": "1.2", "title": "Middle", "start_seconds": 1, "end_seconds": 2, "narrative_role": "explanation", "key_points": ["Middle fact", "Middle context"], "speaker_note": "", "template": "full_scene", "source_segment_ids": [1]},
                    {"id": "1.3", "title": "Close", "start_seconds": 2, "end_seconds": 3, "narrative_role": "closing", "key_points": ["Closing fact", "Closing context"], "speaker_note": "", "template": "hero", "source_segment_ids": [2]},
                ],
            }],
        }

        def hero(number: int, node_id: str, start: float, end: float, heading: str, source_id: int) -> dict[str, object]:
            return {
                "number": number, "outline_node_id": node_id, "start_seconds": start, "end_seconds": end,
                "topic": heading, "narrative_purpose": "open or close the lesson", "template": "hero",
                "on_image_text": {"heading": heading, "description": "A calm lesson frame.", "key_points": [], "keywords": [], "bullet_icon_concepts": [], "speaker_note": ""},
                "scene_subject": "A calm Earth horizon opening the lesson from low orbit",
                "metaphor": {"name": "Earth horizon", "visual_logic": "The horizon establishes the lesson subject."},
                "diegetic_annotations": [], "embedded_artifact": {"kind": "none", "items": []},
                "text_box_region": "quiet title region", "source_segment_ids": [source_id],
            }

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
            "slides": [hero(1, "1.1", 0, 1, "Opening", 0), hero(2, "1.3", 2, 3, "Closing", 2)],
        }
        responses = [preflight, tree, invalid_claims, invalid_claims, invalid_claims, invalid_claims, plan]
        calls: list[str] = []

        class IsolatingPlanningClient:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def request_json(self, _prompt, schema, **_kwargs):
                calls.append(schema["$id"])
                payload = responses.pop(0)
                return ResponseResult(
                    payload=payload, raw_text=json.dumps(payload), request_id=f"request-{len(calls)}",
                    time_to_first_byte=0.01, duration_seconds=0.02,
                    usage=ProviderUsage(input_tokens=1, output_tokens=1, total_tokens=2, cached_input_tokens=0, reasoning_tokens=0),
                    finish_reason="stop",
                )

        with tempfile.TemporaryDirectory(prefix="a2v-claim-isolation-") as name:
            root = Path(name)
            (root / "modules").mkdir()
            shutil.copytree(
                Path(__file__).resolve().parents[1] / "modules" / "education",
                root / "modules" / "education",
            )
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="lesson.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
            )
            store.update_hashes("ABCD1234", transcript_sha256="a" * 64)
            emitted: list[tuple[str, dict[str, object]]] = []
            result = PlanningService(
                settings=Settings.from_environment(root), store=store, artifacts=artifacts,
                client_factory=IsolatingPlanningClient,
            ).run(
                session=store.get_session("ABCD1234"),
                transcript={
                    "version": 1, "language": "en", "duration_seconds": 3.0,
                    "segments": [
                        {"id": 0, "start_seconds": 0, "end_seconds": 1, "text": "Opening fact", "words": []},
                        {"id": 1, "start_seconds": 1, "end_seconds": 2, "text": "Middle fact without absolute language", "words": []},
                        {"id": 2, "start_seconds": 2, "end_seconds": 3, "text": "Closing fact", "words": []},
                    ],
                },
                attempt=1,
                emit=lambda _stage, kind, **payload: emitted.append((kind, payload)),
            )
            claim_artifact = artifacts.read_json("ABCD1234", "claim-extraction.json")
            plan_artifact = artifacts.read_json("ABCD1234", "plan.md")
            image_map = artifacts.read_json("ABCD1234", "images.json")

        self.assertEqual(calls, [
            "audio2video_outline_preflight", "audio2video_transcript_tree",
            "audio2video_claim_extraction", "audio2video_claim_extraction", "audio2video_claim_extraction", "audio2video_claim_extraction",
            "audio2video_plan",
        ])
        self.assertEqual(result["version"], 2)
        self.assertEqual([item["outline_node_id"] for item in claim_artifact["claims"]], ["1.1", "1.3"])
        self.assertEqual([item["outline_node_id"] for item in claim_artifact["quarantined_nodes"]], ["1.2"])
        self.assertEqual(claim_artifact["quarantined_nodes"][0]["attempts"], 3)
        retries = [payload for kind, payload in emitted if kind == "validation_retry"]
        self.assertEqual(len(retries), 3)
        self.assertEqual({payload["issues"][0]["node_id"] for payload in retries}, {"1.2"})
        self.assertEqual(len([1 for kind, _payload in emitted if kind == "validation_scoped_merge"]), 3)
        self.assertTrue(all("target_issue" in item for item in claim_artifact["repair_history"]))
        self.assertTrue(all(
            item["preserved_claim_count"] == len(item["preserved_node_ids"])
            for item in claim_artifact["repair_history"]
        ))
        exhausted = [payload for kind, payload in emitted if kind == "validation_exhausted"]
        self.assertEqual(exhausted[-1]["last_validator_output"]["node_id"], "1.2")
        self.assertEqual([item["outline_node_id"] for item in plan_artifact["slides"]], ["1.1", "1.3"])
        self.assertEqual(plan_artifact["slides"][0]["end_seconds"], 2.0)
        self.assertEqual(image_map["excluded_node_ids"], ["1.2"])
        self.assertEqual(image_map["slides"][0]["end_seconds"], 2.0)
        self.assertIn("stage2_started", [kind for kind, _payload in emitted])

    def test_stage1_no_progress_blocks_stage2_without_repeating_same_repair(self) -> None:
        preflight = {
            "version": 1,
            "title": "Three steps",
            "transcript_language": "english",
            "sections": [{
                "number": 1, "title": "The lesson", "start_seconds": 0, "end_seconds": 3,
                "planned_nodes": ["one", "two", "three"],
            }],
        }
        invalid_tree = {
            "version": 1,
            "title": "Three steps",
            "transcript_language": "english",
            "sections": [{
                "number": 1, "title": "The lesson", "start_seconds": 0, "end_seconds": 3,
                "nodes": [],
            }],
        }
        responses = [preflight, invalid_tree, invalid_tree]
        calls: list[str] = []

        class AlwaysInvalidPlanningClient:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def request_json(self, _prompt, schema, **_kwargs):
                calls.append(schema["$id"])
                payload = responses.pop(0)
                return ResponseResult(
                    payload=payload, raw_text=json.dumps(payload), request_id=f"request-{len(calls)}",
                    time_to_first_byte=0.01, duration_seconds=0.02,
                    usage=ProviderUsage(input_tokens=1, output_tokens=1, total_tokens=2, cached_input_tokens=0, reasoning_tokens=0),
                    finish_reason="stop",
                )

        with tempfile.TemporaryDirectory(prefix="a2v-stage1-blocked-") as name:
            root = Path(name)
            (root / "modules").mkdir()
            shutil.copytree(
                Path(__file__).resolve().parents[1] / "modules" / "education",
                root / "modules" / "education",
            )
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            artifacts.create_session("ABCD1234")
            store.create_session(
                session_id="ABCD1234", source_filename="lesson.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", transcription_language="english",
            )
            store.update_hashes("ABCD1234", transcript_sha256="a" * 64)
            service = PlanningService(
                settings=Settings.from_environment(root), store=store, artifacts=artifacts,
                client_factory=AlwaysInvalidPlanningClient,
            )
            emitted: list[tuple[str, dict[str, object]]] = []
            with self.assertRaises(OutlineValidationError) as raised:
                service.run(
                    session=store.get_session("ABCD1234"),
                    transcript={
                        "version": 1, "language": "en", "duration_seconds": 3.0,
                        "segments": [
                            {"id": 0, "start_seconds": 0, "end_seconds": 1, "text": "One", "words": []},
                            {"id": 1, "start_seconds": 1, "end_seconds": 2, "text": "Two", "words": []},
                            {"id": 2, "start_seconds": 2, "end_seconds": 3, "text": "Three", "words": []},
                        ],
                    },
                    attempt=1,
                    emit=lambda _stage, kind, **payload: emitted.append((kind, payload)),
                )
            context = artifacts.read_json("ABCD1234", "analysis_context.json")

        self.assertEqual(calls, ["audio2video_outline_preflight", "audio2video_transcript_tree", "audio2video_transcript_tree"])
        self.assertEqual(sum(kind == "validation_retry" for kind, _payload in emitted), 1)
        no_progress = [payload for kind, payload in emitted if kind == "validation_no_progress"]
        self.assertEqual(len(no_progress), 1)
        self.assertEqual(no_progress[0]["validation_attempt"], 1)
        retries = [payload for kind, payload in emitted if kind == "validation_retry"]
        self.assertTrue(retries[-1]["issues"])
        self.assertNotIn("stage2_started", [kind for kind, _payload in emitted])
        self.assertIn("blocked on Stage 1 validation", str(raised.exception))
        self.assertEqual(context["pipeline"]["status"], "blocked")
        self.assertEqual(context["pipeline"]["blocked_stage"], "outline")
        self.assertFalse(artifacts.exists("ABCD1234", "plan.md"))
        self.assertFalse(artifacts.exists("ABCD1234", "images.json"))

    def test_responses_terminal_completion_does_not_read_a_broken_transport_tail(self) -> None:
        """A real terminal event is final; a pre-terminal disconnect is still an error."""
        picture = BytesIO()
        Image.new("RGB", (32, 18), (40, 90, 120)).save(picture, format="PNG")
        encoded = base64.b64encode(picture.getvalue()).decode("ascii")
        for route in ("planner", "image"):
            for completed in (False, True):
                with self.subTest(route=route, completed=completed):
                    events = ([{"type": "response.output_text.delta", "delta": "{}"}]
                              if route == "planner" else
                              [{"type": "response.output_item.done", "item": {
                                  "type": "image_generation_call", "result": encoded}}])
                    if completed:
                        events.append({"type": "response.completed", "response": {
                            "status": "completed", "output": [], "usage": {"output_tokens": 2}}})

                    class BrokenTail(httpx.SyncByteStream):
                        def __iter__(self):
                            for event in events:
                                yield f"data: {json.dumps(event)}\n\n".encode()
                            raise httpx.RemoteProtocolError(
                                "peer closed connection without sending complete message body (incomplete chunked read)")

                        def close(self):
                            pass

                    transport = httpx.MockTransport(lambda request: httpx.Response(
                        200, headers={"content-type": "text/event-stream", "x-request-id": "terminal-regression"},
                        stream=BrokenTail()))
                    credentials = type("Credentials", (), {"get": lambda _self: AuthSnapshot(
                        "access", "refresh", "account", "chatgpt", time.time() + 3600, None, "fingerprint")})()
                    client_type = OpenAIResponsesClient if route == "planner" else OpenAIResponsesImageGenerator
                    with httpx.Client(transport=transport) as http:
                        client = client_type(credentials=credentials, http_client=http)
                        def request():
                            if route == "planner":
                                return client.request_json("Return JSON", {"type": "object"}, max_attempts=1)
                            return client.generate(prompt="A frame")
                        if not completed:
                            with self.assertRaises(OpenAINetworkError):
                                request()
                        else:
                            result = request()
                            if route == "planner":
                                self.assertEqual(result.payload, {})
                                self.assertEqual(result.usage.output_tokens, 2)
                                self.assertEqual(result.finish_reason, "completed")
                            else:
                                self.assertEqual(result["b64_json"], encoded)

    def test_responses_planner_stream_rejects_heartbeat_without_semantic_progress(self) -> None:
        """Transport heartbeats must not keep a stalled planner stream alive."""

        class HeartbeatStream(httpx.SyncByteStream):
            def __iter__(self):
                yield b"data: {\"type\":\"response.created\"}\n\n"
                time.sleep(0.02)
                yield b": keep-alive\n\n"

            def close(self) -> None:
                return None

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "x-request-id": "req-heartbeat-only"},
                stream=HeartbeatStream(),
            )

        credentials = type(
            "Credentials",
            (),
            {"get": lambda _self: AuthSnapshot("access", "refresh", "account", "chatgpt", time.time() + 3600, None, "fingerprint")},
        )()
        client = OpenAIResponsesClient(
            credentials=credentials,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            timeout_seconds=5,
        )

        with patch("backend.openai_integration.STREAM_IDLE_TIMEOUT_SECONDS", 0.01):
            with self.assertRaisesRegex(OpenAINetworkError, "semantic progress"):
                client.request_json(
                    "Return a JSON object.",
                    {"type": "object", "properties": {}, "additionalProperties": False},
                    max_attempts=1,
                )

    def test_responses_planner_stream_accepts_reasoning_summary_as_progress(self) -> None:
        class ReasoningStream(httpx.SyncByteStream):
            def __iter__(self):
                yield b'data: {"type":"response.created"}\n\n'
                for _ in range(3):
                    time.sleep(0.02)
                    yield b'data: {"type":"response.reasoning_summary_text.delta","delta":"thinking"}\n\n'
                yield b'data: {"type":"response.output_text.delta","delta":"{}"}\n\n'
                yield b'data: {"type":"response.completed","response":{"status":"completed","usage":{}}}\n\n'

            def close(self) -> None:
                return None

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(json.loads(request.content)["reasoning"]["summary"], "auto")
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=ReasoningStream())

        credentials = type(
            "Credentials", (),
            {"get": lambda _self: AuthSnapshot("access", "refresh", "account", "chatgpt", time.time() + 3600, None, "fingerprint")},
        )()
        client = OpenAIResponsesClient(
            credentials=credentials,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            timeout_seconds=5,
        )
        with patch("backend.openai_integration.STREAM_IDLE_TIMEOUT_SECONDS", 0.04):
            result = client.request_json(
                "Return a JSON object.",
                {"type": "object", "properties": {}, "additionalProperties": False},
                reasoning_effort="xhigh", max_attempts=1,
            )
        self.assertEqual(result.payload, {})

    def test_responses_image_stream_emits_real_partials_and_final_result(self) -> None:
        image = Image.new("RGB", (32, 18), (120, 80, 40))
        image_bytes = BytesIO()
        image.save(image_bytes, format="PNG")
        encoded = base64.b64encode(image_bytes.getvalue()).decode("ascii")
        events = [
            {"type": "response.image_generation_call.partial_image", "partial_image_b64": encoded, "partial_image_index": 0},
            {"type": "response.image_generation_call.completed", "item_id": "img-call-1"},
            {"type": "response.output_item.done", "item": {"type": "image_generation_call", "result": encoded}},
            {"type": "response.completed", "response": {"output": []}},
        ]
        request_payload: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            request_payload.update(json.loads(request.content.decode("utf-8")))
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream", "x-request-id": "req-image-1"}, content=body.encode("utf-8"))

        credentials = type(
            "Credentials",
            (),
            {"get": lambda _self: AuthSnapshot("access", "refresh", "account", "chatgpt", time.time() + 3600, None, "fingerprint")},
        )()
        partials: list[dict[str, object]] = []
        generator = OpenAIResponsesImageGenerator(
            credentials=credentials,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            partial_images=2,
        )
        result = generator.generate(prompt="A documentary 16:9 frame", on_progress=partials.append)

        self.assertEqual(result["b64_json"], encoded)
        self.assertEqual(result["route"], RESPONSES_IMAGE_GENERATION_ROUTE)
        self.assertEqual(len(partials), 1)
        self.assertEqual(partials[0]["partial_image_index"], 0)
        self.assertNotIn("action", request_payload)
        self.assertEqual(request_payload["stream"], True)
        self.assertEqual(request_payload["model"], OPENAI_MODEL)
        self.assertIsInstance(request_payload["input"], list)
        self.assertEqual(request_payload["input"][0]["role"], "user")
        self.assertEqual(request_payload["tools"], [{"type": "image_generation", "model": GPT_IMAGE_MODEL, "partial_images": 2, "quality": "high", "size": IMAGE_GENERATION_SIZE}])

    def test_responses_image_stream_accepts_final_result_on_completed_image_call(self) -> None:
        image = Image.new("RGB", (32, 18), (40, 90, 120))
        image_bytes = BytesIO()
        image.save(image_bytes, format="PNG")
        encoded = base64.b64encode(image_bytes.getvalue()).decode("ascii")
        events = [
            {"type": "response.image_generation_call.completed", "item_id": "img-call-2", "result": encoded},
            {"type": "response.completed", "response": {"output": []}},
        ]

        def handler(_request: httpx.Request) -> httpx.Response:
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))

        credentials = type(
            "Credentials",
            (),
            {"get": lambda _self: AuthSnapshot("access", "refresh", "account", "chatgpt", time.time() + 3600, None, "fingerprint")},
        )()
        generator = OpenAIResponsesImageGenerator(
            credentials=credentials,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

        result = generator.generate(prompt="A documentary 16:9 frame")

        self.assertEqual(result["b64_json"], encoded)

    def test_responses_image_stream_refreshes_an_expired_grant_once(self) -> None:
        image = Image.new("RGB", (32, 18), (120, 80, 40))
        image_bytes = BytesIO()
        image.save(image_bytes, format="PNG")
        encoded = base64.b64encode(image_bytes.getvalue()).decode("ascii")
        events = [
            {"type": "response.completed", "response": {"output": [{"type": "image_generation_call", "result": encoded}]}},
        ]
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(
                    401,
                    headers={"content-type": "application/json"},
                    stream=httpx.ByteStream(
                        json.dumps({"error": {"code": "invalid_token"}}).encode("utf-8")
                    ),
                )
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))

        class RefreshingCredentials:
            def __init__(self) -> None:
                self.refreshes = 0

            def get(self) -> AuthSnapshot:
                return AuthSnapshot("access", "refresh", "account", "chatgpt", time.time() + 3600, None, "fingerprint")

            def refresh(self, *, previous: AuthSnapshot) -> AuthSnapshot:
                self.refreshes += 1
                self.assert_previous = previous
                return self.get()

        credentials = RefreshingCredentials()
        generator = OpenAIResponsesImageGenerator(
            credentials=credentials,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

        result = generator.generate(prompt="A documentary 16:9 frame")

        self.assertEqual(result["b64_json"], encoded)
        self.assertEqual(calls, 2)
        self.assertEqual(credentials.refreshes, 1)


if __name__ == "__main__":
    unittest.main()
