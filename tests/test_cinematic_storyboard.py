from __future__ import annotations

import unittest
from pathlib import Path

from backend.cinematic_storyboard import (
    CHARACTER_PANEL_ROLES,
    LOCATION_PANEL_ROLES,
    CinematicStoryboardLockError,
    attach_cinematic_slide_locks,
    validate_cinematic_lock_analysis,
    validate_cinematic_slide_projection,
)
from backend.genre_modules import load_genre_module, module_metadata
from backend.schemas import validate_plan


ROOT = Path(__file__).resolve().parents[1]


def _panels(roles: tuple[str, ...], prefix: str) -> list[dict[str, str]]:
    return [{"role": role, "line": f"{prefix} panel {role} preserves the source-grounded continuity."} for role in roles]


def _transcript() -> dict:
    return {
        "version": 1,
        "language": "english",
        "duration_seconds": 10.0,
        "segments": [
            {"id": 0, "start": 0.0, "end": 5.0, "text": "Ari enters the observatory and checks the old telescope."},
            {"id": 1, "start": 5.0, "end": 10.0, "text": "Ari raises the telescope toward the ridge."},
        ],
    }


def _slide(number: int, start: float, end: float, segment_ids: list[int]) -> dict:
    return {
        "number": number,
        "outline_node_id": f"1.{number}",
        "start_seconds": start,
        "end_seconds": end,
        "topic": "Ari observes the ridge" if number == 2 else "Ari enters the observatory",
        "narrative_purpose": "A source-grounded cinematic beat",
        "template": "full_scene",
        "on_image_text": {
            "heading": "A quiet observation",
            "description": "Ari studies the physical scene without changing it.",
            "key_points": ["Ari handles the telescope."],
            "keywords": [],
            "bullet_icon_concepts": [],
            "speaker_note": "",
        },
        "scene_subject": "Ari in one real observatory with an old telescope and a visible ridge beyond it.",
        "metaphor": {
            "name": "careful observation",
            "visual_logic": "The telescope and Ari's posture make the observation physically legible.",
        },
        "diegetic_annotations": [],
        "embedded_artifact": {"kind": "none", "items": []},
        "text_box_region": "none",
        "source_segment_ids": segment_ids,
    }


def _plan() -> dict:
    module = load_genre_module("cinematic-storyboard", ROOT)
    metadata = module_metadata(module)
    return validate_plan(
        {
            "version": 2,
            "title": "Continuity lock test",
            "transcript_language": "english",
            "genre": module.id,
            "genre_module": metadata,
            "genre_module_context": module.prompt_context(),
            "coverage_policy": {"mode": "continuous", "description": "Two source-backed beats."},
            "slides": [_slide(1, 0.0, 5.0, [0]), _slide(2, 5.0, 10.0, [1])],
        },
        duration_seconds=10.0,
        segment_ids=[0, 1],
        expected_language="english",
        genre=module.id,
        genre_module_metadata=metadata,
        genre_module_context=module.prompt_context(),
        compile_image_prompts=False,
    )


def _payload(*, second_start: str = "provider used a different starting phrase") -> dict:
    return {
        "version": 1,
        "characters": [{
            "id": "ari",
            "name": "Ari",
            "source_segment_ids": [0, 1],
            "source_anchors": ["Ari", "Ari enters the observatory"],
            "identity_lock": "Ari remains the same source-grounded observer across the two frames.",
            "panels": _panels(CHARACTER_PANEL_ROLES, "Ari identity"),
        }],
        "locations": [{
            "id": "observatory",
            "name": "observatory",
            "source_segment_ids": [0],
            "source_anchors": ["observatory"],
            "environment_lock": "The observatory remains one coherent physical location with the telescope and ridge.",
            "panels": _panels(LOCATION_PANEL_ROLES, "Observatory environment"),
        }],
        "slides": [
            {
                "number": 1,
                "source_segment_ids": [0],
                "visual_beat": "Ari enters and checks the old telescope in the observatory.",
                "active_character_ids": ["ari"],
                "active_location_ids": ["observatory"],
                "evidence_quotes": ["Ari enters the observatory"],
                "diegetic_annotations": [],
                "starting_state": "Ari is standing at the observatory entrance.",
                "ending_state": "Ari has one hand on the old telescope.",
                "state_changes": ["Ari moves from the entrance to the telescope."],
            },
            {
                "number": 2,
                "source_segment_ids": [1],
                "visual_beat": "Ari raises the telescope toward the ridge.",
                "active_character_ids": ["ari"],
                "active_location_ids": ["observatory"],
                "evidence_quotes": ["Ari raises the telescope toward the ridge"],
                "diegetic_annotations": [],
                "starting_state": second_start,
                "ending_state": "Ari is looking through the telescope toward the ridge.",
                "state_changes": ["The telescope is raised toward the ridge."],
            },
        ],
    }


class CinematicStoryboardContinuityTest(unittest.TestCase):
    def test_annotation_revision_preserves_all_other_committed_facts(self) -> None:
        import hashlib
        import json
        from copy import deepcopy
        from backend.cinematic_storyboard import validate_cinematic_annotation_revision

        def seal(value):
            value["manifest_sha256"] = hashlib.sha256(json.dumps(
                {k: v for k, v in value.items() if k != "manifest_sha256"},
                ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")).hexdigest()
            return value

        original = validate_cinematic_lock_analysis(payload=_payload(), transcript=_transcript(), plan=_plan())
        # The original Unicode word-boundary bug read कम inside कम्प्यूटर.
        original["slides"][0]["source_window_text"] = "विज्ञान, कम्प्यूटर, तर्क शक्ति"
        original["slides"][0]["diegetic_annotations"] = [
            {"label": "कम", "detail": "small remaining space", "device": "relative_amount", "quantity_kind": "proportion"},
        ]
        seal(original)
        revised = deepcopy(original)
        revised["annotation_revision_of"] = original["manifest_sha256"]
        revised["slides"][0]["diegetic_annotations"] = []
        seal(revised)
        validate_cinematic_annotation_revision(revised, manifest=original)
        for field, value in (("source_window_text", "another source"), ("starting_state", "another state"),
                             ("evidence_quotes", ["another event"]), ("active_character_ids", [])):
            with self.subTest(field=field):
                invalid = deepcopy(revised)
                invalid["slides"][0][field] = value
                seal(invalid)
                with self.assertRaises(CinematicStoryboardLockError):
                    validate_cinematic_annotation_revision(invalid, manifest=original)
        invalid = deepcopy(revised)
        invalid["slides"][0]["diegetic_annotations"] = original["slides"][0]["diegetic_annotations"]
        seal(invalid)
        with self.assertRaises(CinematicStoryboardLockError):
            validate_cinematic_annotation_revision(invalid, manifest=original)
        invalid = deepcopy(revised)
        invalid["manifest_sha256"] = "0" * 64
        with self.assertRaises(CinematicStoryboardLockError):
            validate_cinematic_annotation_revision(invalid, manifest=original)

    def test_cinematic_annotation_placement_metadata_is_not_visible_copy(self) -> None:
        from backend.schemas import _normalise_annotations
        native = {"detail": "Limited time is conveyed by the small remaining clear space beside the crowded books and notes; no numeric value.",
                  "device": "relative_amount", "label": "कम", "quantity_kind": "proportion"}
        result = _normalise_annotations([native], node_id="1.11", template="full_scene", language="hindi",
                                        require_annotation=False, detail_is_visible=False)
        self.assertEqual(result, [native])
        from backend.schemas import PlanValidationError
        with self.assertRaises(PlanValidationError):
            _normalise_annotations([{**native, "label": "Limited"}], node_id="1.11", template="full_scene", language="hindi",
                                   require_annotation=False, detail_is_visible=False)
        with self.assertRaises(PlanValidationError):
            _normalise_annotations([native], node_id="1.11", template="full_scene", language="hindi", require_annotation=False)

    def test_quantity_contract_reads_locked_source_not_future_candidate_metadata(self) -> None:
        from backend.schemas import _quantity_source_text, _quantity_contract_issues
        slide = {
            "number": 2, "topic": "A future 50 km boundary",
            "on_image_text": {"key_points": ["A future 30 day deadline"]},
            "cinematic_continuity": {"source_window_text": "The wait lasts 3 hours."},
        }
        self.assertEqual(_quantity_source_text(slide), "The wait lasts 3 hours.")
        issues = _quantity_contract_issues(slide, [])
        self.assertTrue(issues)
        self.assertTrue(all("50" not in str(issue.offending_text) and "30 day" not in str(issue.offending_text) for issue in issues))

    def test_slide_lock_request_binds_quotes_to_each_window_not_the_whole_story(self) -> None:
        from backend.cinematic_lock_batches import build_slide_lock_request
        transcript = _transcript()
        plan = _plan()
        plan["slides"][1]["scene_subject"] = "UNTRUSTED_FUTURE_EVENT"
        registry = validate_cinematic_lock_analysis(payload={**_payload(), "slides": []}, transcript=transcript, plan={"slides": []})
        prompt, schema = build_slide_lock_request(transcript=transcript, slides=plan["slides"], registry=registry,
                                                 prior_state="The coat is wet.", module_context="cinematic source policy")
        variants = schema["properties"]["slides"]["items"]["anyOf"]
        self.assertEqual(variants[1]["properties"]["number"]["const"], 2)
        self.assertEqual(variants[1]["properties"]["source_segment_ids"]["items"]["enum"], [1])
        self.assertEqual(variants[1]["properties"]["evidence_quotes"]["items"]["enum"], [transcript["segments"][1]["text"]])
        self.assertNotIn(transcript["segments"][0]["text"], variants[1]["properties"]["evidence_quotes"]["items"]["enum"])
        self.assertIn("The coat is wet.", prompt)
        self.assertNotIn("UNTRUSTED_FUTURE_EVENT", prompt)

    def test_entity_labels_are_owned_by_verbatim_source_not_asr_rewrites(self) -> None:
        # Exact failed name and actual Groq spelling from QSFQ9780, segment 0.
        source = "इमेजन कीजिए एक एक एसी मारोथॉन रेस जहां फर्स्स, सेकंड या थर्ड आने वाले को कुछ"
        transcript = {"language": "hindi", "segments": [{"id": 0, "text": source}]}
        plan = {"slides": [_slide(1, 0, 5, [0])]}
        payload = _payload()
        payload["characters"] = []
        payload["locations"][0].update(
            id="race", name="मैराथन रेस", source_anchors=["मारोथॉन रेस"], source_segment_ids=[0])
        payload["slides"] = payload["slides"][:1]
        payload["slides"][0].update(active_character_ids=[], active_location_ids=["race"], evidence_quotes=["मारोथॉन रेस"])
        normalized = validate_cinematic_lock_analysis(payload=payload, transcript=transcript, plan=plan)
        self.assertEqual(normalized["locations"][0]["name"], "मारोथॉन रेस")
        self.assertEqual(payload["locations"][0]["name"], "मैराथन रेस")
        payload["locations"][0]["source_anchors"] = ["अटलांटिस"]
        with self.assertRaisesRegex(CinematicStoryboardLockError, "non-verbatim source anchor"):
            validate_cinematic_lock_analysis(payload=payload, transcript=transcript, plan=plan)

    def test_source_language_code_is_normalized_before_window_annotation_validation(self) -> None:
        source = "विवारिक तोर पर देखा जाए तो तयारी के लिए सिर्फ 30 दिन या और सठीक कहूं तो रहाएं"
        transcript = {"language": "hi", "segments": [{"id": 10, "text": source}]}
        plan = {"slides": [_slide(7, 0, 5, [10])]}
        payload = {"version": 1, "characters": [], "locations": [], "slides": [{
            "number": 7, "source_segment_ids": [10], "visual_beat": "A preparation calendar shows the available 30 days.",
            "active_character_ids": [], "active_location_ids": [], "evidence_quotes": [source],
            "starting_state": "The examination is near.", "ending_state": "Preparation time is 30 days.",
            "state_changes": [], "diegetic_annotations": [{"label": "30 दिन", "detail": "तैयारी के लिए 30 दिन",
                "device": "timekeeper", "quantity_kind": "duration"}],
        }]}
        result = validate_cinematic_lock_analysis(payload=payload, transcript=transcript, plan=plan)
        self.assertEqual(result["slides"][0]["diegetic_annotations"][0]["label"], "30 दिन")

    def test_compiled_source_window_preserves_json_escaped_newlines_and_quotes(self) -> None:
        from backend.schemas import compose_image_prompt, _compiled_prompt_issues
        slide = _slide(2, 5, 10, [1, 2, 3])
        source = 'एक्स्ट्रा इनाम नहीं मिलता\nमतलब जो धावक गिरते पड़ते\nबस "फिनिश लाइन" पार कर ले'
        slide["cinematic_continuity"] = {"visual_beat": "A struggling runner crosses the finish line.",
            "source_window_text": source, "evidence_quotes": source.splitlines(),
            "source_segment_ids": [1, 2, 3], "timestamp_window": {"start_seconds": 5, "end_seconds": 10},
            "starting_state": "The runner approaches.", "ending_state": "The runner crosses.", "active_references": []}
        slide["image_prompt"] = compose_image_prompt(slide, transcript_language="english", genre="cinematic-storyboard")
        self.assertEqual(_compiled_prompt_issues(slide, genre="cinematic-storyboard"), [])
        slide["image_prompt"] = slide["image_prompt"].replace("एक्स्ट्रा इनाम नहीं मिलता", "अन्य कथन")
        self.assertTrue(any("locked source_window_text" in i.rule for i in _compiled_prompt_issues(slide, genre="cinematic-storyboard")))

    def test_lock_validator_threads_prior_ending_state_and_rejects_out_of_window_evidence(self) -> None:
        normalized = validate_cinematic_lock_analysis(
            payload=_payload(), transcript=_transcript(), plan=_plan()
        )
        self.assertEqual(
            normalized["slides"][1]["starting_state"],
            normalized["slides"][0]["ending_state"],
        )
        self.assertEqual(
            normalized["slides"][1]["state_alignment"]["mode"],
            "host_threaded",
        )
        self.assertEqual(
            normalized["slides"][1]["state_alignment"]["provider_starting_state"],
            "provider used a different starting phrase",
        )

        bad = _payload()
        bad["slides"][1]["evidence_quotes"] = ["Ari enters the observatory"]
        with self.assertRaises(CinematicStoryboardLockError):
            validate_cinematic_lock_analysis(payload=bad, transcript=_transcript(), plan=_plan())

    def test_lock_validator_projects_repeated_slide_ids_from_the_canonical_plan_window(self) -> None:
        payload = _payload()
        payload["slides"][1]["source_segment_ids"] = [0]
        normalized = validate_cinematic_lock_analysis(
            payload=payload, transcript=_transcript(), plan=_plan()
        )
        self.assertEqual(normalized["slides"][1]["source_segment_ids"], [1])

    def test_exact_sheet_lines_and_lock_state_reach_effective_prompt_without_education_scaffold(self) -> None:
        plan = _plan()
        plan["slides"][1]["scene_subject"] = "UNTRUSTED_FUTURE_SCENE at an observatory."
        plan["slides"][1]["narrative_purpose"] = "UNTRUSTED_FUTURE_PURPOSE"
        plan["slides"][1]["on_image_text"]["key_points"] = ["UNTRUSTED_FUTURE_FACT appears."]
        plan["slides"][1]["metaphor"]["visual_logic"] = "UNTRUSTED_FUTURE_METAPHOR appears."
        manifest = validate_cinematic_lock_analysis(
            payload=_payload(), transcript=_transcript(), plan=plan
        )
        manifest.update({
            "manifest_sha256": "a" * 64,
            "artifact_sha256": "b" * 64,
            "reference_conditioning": {"status": "accepted", "route": "test-boundary"},
        })
        for entity in [*manifest["characters"], *manifest["locations"]]:
            entity["sheet"] = {
                "path": f"cinematic/{'characters' if entity['id'] == 'ari' else 'locations'}/{entity['id']}.png",
                "sha256": "c" * 64,
            }
        locked = attach_cinematic_slide_locks(plan=plan, manifest=manifest)
        locked["cinematic_lock"]["artifact_sha256"] = manifest["artifact_sha256"]
        normalized = validate_plan(
            locked,
            duration_seconds=10.0,
            segment_ids=[0, 1],
            expected_language="english",
            genre="cinematic-storyboard",
            genre_module_metadata=locked["genre_module"],
            genre_module_context=locked["genre_module_context"],
        )
        prompt = normalized["slides"][1]["image_prompt"]
        self.assertIn("CINEMATIC STORY CONTINUITY LOCK", prompt)
        self.assertIn("VERBATIM SHEET LINE: IDENTITY LOCK — Ari:", prompt)
        self.assertIn("ASSIGNED TRANSCRIPT WINDOW: segment_ids=[1]; start_seconds=5.0; end_seconds=10.0", prompt)
        self.assertIn("STARTING STATE: Ari has one hand on the old telescope.", prompt)
        self.assertIn("Ari raises the telescope toward the ridge", prompt)
        self.assertNotIn("SMALL BULLET MARKERS", prompt)
        self.assertNotIn("ONE BOLD GOLD KEYWORD PER BULLET", prompt)
        self.assertNotIn("HERO STRUCTURE", prompt)
        self.assertNotIn("educational slide", prompt.casefold())
        self.assertNotIn("UNTRUSTED_FUTURE", prompt)
        validate_cinematic_slide_projection(normalized["slides"][1], manifest=manifest)
        normalized["slides"][1]["cinematic_continuity"]["source_window_text"] = "A future event."
        with self.assertRaisesRegex(CinematicStoryboardLockError, "committed source-window lock"):
            validate_cinematic_slide_projection(normalized["slides"][1], manifest=manifest)


if __name__ == "__main__":
    unittest.main()
