from __future__ import annotations

import unittest

from backend.genre_modules import pacing_policy_for
from backend.planning_service import (
    build_outline_repair_prompt,
    build_outline_prompt,
    build_planner_prompt,
    build_preflight_prompt,
    build_preflight_repair_prompt,
    canonicalize_outline_sections,
    normalise_outline_pacing_candidate,
    outline_tree_schema_for,
    _stage1_context_matches,
)
from backend.render_contract import build_session_render_context
from backend.schemas import (
    _canonicalize_outline_section_nodes,
    _canonicalize_transcript_window_ids,
    _pacing_window_issues,
    _retime_outline_nodes_to_cadence,
    _transcript_window_issues,
    OutlineValidationError,
    validate_outline,
    validate_outline_preflight,
    validate_plan,
)


class PacingPolicyTest(unittest.TestCase):
    def test_provider_claim_and_plan_counts_follow_large_validated_outline(self) -> None:
        from backend.planning_service import CLAIM_EXTRACTION_SCHEMA, PLANNER_SCHEMA, schema_for_item_count
        for schema, field in ((CLAIM_EXTRACTION_SCHEMA, "claims"), (PLANNER_SCHEMA, "slides")):
            with self.subTest(field=field):
                bound = schema_for_item_count(schema, field, 237)["properties"][field]
                self.assertEqual((bound["minItems"], bound["maxItems"]), (237, 237))
                self.assertEqual(schema["properties"][field]["maxItems"], 200)
                repair = schema_for_item_count(schema, field, 1)["properties"][field]
                self.assertEqual((repair["minItems"], repair["maxItems"]), (1, 1))

    def test_plan_validator_accepts_all_nodes_above_legacy_deck_cap(self) -> None:
        from tests.test_cinematic_storyboard import _slide
        slides = [_slide(n, (n - 1) * 5, n * 5, [n - 1]) for n in range(1, 238)]
        nodes = {s["outline_node_id"]: {"id": s["outline_node_id"], "template": "full_scene",
                 "start_seconds": s["start_seconds"], "end_seconds": s["end_seconds"],
                 "source_segment_ids": s["source_segment_ids"]} for s in slides}
        result = validate_plan({"version": 2, "title": "Long narrated storyboard",
            "transcript_language": "english", "coverage_policy": {"mode": "continuous",
            "description": "One frame for every validated node."}, "slides": slides},
            duration_seconds=1185, segment_ids=range(237), expected_language="english",
            outline_nodes=nodes, genre="cinematic-storyboard")
        self.assertEqual(len(result["slides"]), 237)

    def test_outline_response_schema_requires_all_committed_sections(self) -> None:
        from backend.planning_service import outline_tree_schema_for
        schema = outline_tree_schema_for("cinematic-storyboard", section_count=12)
        sections_schema = schema["properties"]["sections"]
        self.assertEqual(sections_schema["minItems"], 12)
        self.assertEqual(sections_schema["maxItems"], 12)
        self.assertLess(len([{"number": 2}]), sections_schema["minItems"])
        self.assertEqual(len([{} for _ in range(12)]), sections_schema["maxItems"])
        # Per-request constraints must not mutate the shared genre schema.
        self.assertNotEqual(outline_tree_schema_for("cinematic-storyboard")["properties"]["sections"]["maxItems"], 12)

    def test_overlap_index_matches_full_scan_at_all_boundaries(self) -> None:
        from backend.schemas import _transcript_overlap_index, TIMELINE_TOLERANCE_SECONDS
        intervals = [
            {"id": 0, "start_seconds": 0.0, "end_seconds": 30.0},
            {"id": 1, "start_seconds": 2.0, "end_seconds": 3.0},
            {"id": 2, "start_seconds": 10.0, "end_seconds": 12.0},
            {"id": 3, "start_seconds": 40.0, "end_seconds": 41.0},
        ]
        lookup = _transcript_overlap_index(reversed(intervals))
        markers = [0, 2, 3, 10, 12, 30, 40, 41]
        markers += [value + offset for value in markers[:] for offset in (-TIMELINE_TOLERANCE_SECONDS, TIMELINE_TOLERANCE_SECONDS)]
        for start in markers:
            for end in markers:
                if end <= start:
                    continue
                expected = {item["id"] for item in intervals
                            if item["end_seconds"] > start + TIMELINE_TOLERANCE_SECONDS
                            and item["start_seconds"] < end - TIMELINE_TOLERANCE_SECONDS}
                self.assertEqual({item["id"] for item in lookup(start, end)}, expected, (start, end))

    def test_stage1_cache_is_invalidated_until_its_contract_is_committed(self) -> None:
        context = {
            "session": {
                "genre": "education",
                "genre_module": {"sha256": "module-hash"},
            },
        }

        self.assertFalse(_stage1_context_matches(
            context, genre_id="education", module_sha256="module-hash",
            contract_sha256="new-contract",
        ))
        context["stage1_contract_sha256"] = "new-contract"
        self.assertTrue(_stage1_context_matches(
            context, genre_id="education", module_sha256="module-hash",
            contract_sha256="new-contract",
        ))
        self.assertFalse(_stage1_context_matches(
            context, genre_id="education", module_sha256="different-module",
            contract_sha256="new-contract",
        ))

    def test_outline_schema_and_repair_collect_all_key_point_count_failures(self) -> None:
        education_schema = outline_tree_schema_for("education")
        story_schema = outline_tree_schema_for("cinematic-storyboard")
        schema_path = ("properties", "sections", "items", "properties", "nodes", "items", "properties", "key_points")
        education_points = education_schema
        story_points = story_schema
        for key in schema_path:
            education_points = education_points[key]
            story_points = story_points[key]
        self.assertEqual((education_points["minItems"], education_points["maxItems"]), (2, 4))
        self.assertEqual((story_points["minItems"], story_points["maxItems"]), (1, 4))

        def node(number: int, start: float, end: float, *, invalid: bool = False) -> dict:
            return {
                "id": f"n-{number}", "title": f"Node {number}",
                "start_seconds": start, "end_seconds": end,
                "narrative_role": "setup" if number == 1 else "closing" if number == 5 else "explanation",
                "key_points": [f"fact {number}"] if invalid else [f"fact {number}a", f"fact {number}b"],
                "speaker_note": "", "template": "hero" if number in {1, 5} else "split_teach",
                "source_segment_ids": [number - 1],
            }

        preflight = [{
            "number": 1, "title": "Five beats", "start_seconds": 0.0, "end_seconds": 45.0,
            "planned_nodes": [f"node {number}" for number in range(1, 6)],
        }]
        rejected = {
            "version": 1, "title": "Five beats", "transcript_language": "english",
            "preflight": preflight,
            "sections": [{
                "number": 1, "title": "Five beats", "start_seconds": 0.0, "end_seconds": 45.0,
                "nodes": [
                    node(1, 0.0, 9.0), node(2, 9.0, 18.0, invalid=True),
                    node(3, 18.0, 27.0), node(4, 27.0, 36.0, invalid=True),
                    node(5, 36.0, 45.0),
                ],
            }],
        }
        with self.assertRaises(OutlineValidationError) as caught:
            validate_outline(
                rejected, duration_seconds=45.0, segment_ids=range(5),
                expected_language="english", genre="education", enforce_pacing=False,
            )
        self.assertEqual([issue.node_id for issue in caught.exception.issues], ["1.2", "1.4"])
        repair_prompt = build_outline_repair_prompt(
            {"version": 1, "language": "english", "segments": []},
            {"sections": preflight}, rejected, caught.exception,
            duration_seconds=45.0, transcript_language="english", genre_module="education",
        )
        self.assertIn('"node_id": "1.2"', repair_prompt)
        self.assertIn('"node_id": "1.4"', repair_prompt)
        self.assertIn("CADENCE OVERRIDES THE PREFLIGHT TARGET COUNT", repair_prompt)
        self.assertIn("merge it with a neighboring source-related node", repair_prompt)
        self.assertNotIn("at least each section's planned node count", repair_prompt)

    def test_duration_bands_are_deterministic(self) -> None:
        self.assertEqual(pacing_policy_for("stick-figure", 299.9).target_seconds, 5.0)
        self.assertEqual(pacing_policy_for("stick-figure", 300.0).target_seconds, 5.0)
        self.assertEqual(pacing_policy_for("stick-figure", 300.1).target_seconds, 10.0)
        self.assertEqual(pacing_policy_for("cinematic-storyboard", 5).target_seconds, 5.0)
        self.assertEqual(pacing_policy_for("cinematic-storyboard", 3600).target_seconds, 5.0)
        self.assertEqual(pacing_policy_for("education", 13 * 60).target_seconds, 10.0)
        self.assertEqual(pacing_policy_for("education", 13 * 60 + 0.1).target_seconds, 15.0)
        self.assertEqual(pacing_policy_for("education", 25 * 60).target_seconds, 15.0)
        self.assertEqual(pacing_policy_for("education", 25 * 60 + 0.1).target_seconds, 20.0)

    def test_outline_host_repairs_education_template_mix_deterministically(self) -> None:
        duration = 120.0
        preflight = [{
            "number": 1,
            "title": "Twelve lesson beats",
            "start_seconds": 0.0,
            "end_seconds": duration,
            "planned_nodes": [f"Beat {index + 1}" for index in range(12)],
        }]
        nodes = []
        for index in range(12):
            template = "hero" if index == 4 else "split_teach"
            nodes.append({
                "id": f"1.{index + 1}",
                "title": f"Beat {index + 1}",
                "start_seconds": float(index * 10),
                "end_seconds": float((index + 1) * 10),
                "narrative_role": "mechanism" if index == 5 else "explanation",
                "key_points": [f"Source fact {index + 1}.", f"Related detail {index + 1}."],
                "speaker_note": "",
                "template": template,
                "source_segment_ids": [index],
            })

        outline = validate_outline(
            {
                "version": 1,
                "title": "Twelve lesson beats",
                "transcript_language": "english",
                "preflight": preflight,
                "sections": [{
                    "number": 1,
                    "title": "Twelve lesson beats",
                    "start_seconds": 0.0,
                    "end_seconds": duration,
                    "nodes": nodes,
                }],
            },
            duration_seconds=duration,
            segment_ids=range(12),
            expected_language="english",
            genre="education",
        )

        body = outline["sections"][0]["nodes"][1:-1]
        full_scene = [node for node in body if node["template"] == "full_scene"]
        self.assertEqual(outline["sections"][0]["nodes"][0]["template"], "hero")
        self.assertEqual(outline["sections"][0]["nodes"][-1]["template"], "hero")
        self.assertFalse(any(node["template"] == "hero" for node in body))
        self.assertEqual(len(full_scene), 1)
        self.assertEqual(full_scene[0]["narrative_role"], "mechanism")
        self.assertGreaterEqual(
            sum(node["template"] == "split_teach" for node in body) / len(body),
            0.75,
        )

    def test_prompts_seed_the_same_host_contract_into_each_planning_pass(self) -> None:
        transcript = {
            "version": 1,
            "language": "english",
            "duration_seconds": 30.0,
            "segments": [
                {"id": 0, "start_seconds": 0.0, "end_seconds": 30.0, "text": "A person walks."},
            ],
        }
        preflight = {
            "version": 1,
            "title": "Test",
            "transcript_language": "english",
            "sections": [{
                "number": 1,
                "title": "Test",
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "planned_nodes": ["a"] * 6,
            }],
        }
        outline = {
            "version": 1,
            "title": "Test",
            "transcript_language": "english",
            "sections": [],
        }
        claims = {}
        for prompt in (
            build_preflight_prompt(transcript, duration_seconds=30.0, transcript_language="english", genre_module="cinematic-storyboard"),
            build_outline_prompt(transcript, preflight, duration_seconds=30.0, transcript_language="english", genre_module="cinematic-storyboard"),
            build_planner_prompt(transcript, outline, "", duration_seconds=30.0, transcript_language="english", claims=claims, genre_module="cinematic-storyboard"),
        ):
            self.assertIn("HOST-ENFORCED", prompt)
            self.assertIn("every 5 seconds", prompt)
            self.assertIn("source_segment_ids", prompt)
            self.assertIn("speaker context", prompt.lower())
        initial_preflight = build_preflight_prompt(
            transcript, duration_seconds=30.0, transcript_language="english", genre_module="cinematic-storyboard",
        )
        self.assertIn("COUNT LOWER BOUND", initial_preflight)
        self.assertIn("ceil(D /", initial_preflight)
        self.assertIn("lower bound AND the ceiling", initial_preflight)
        cinematic_outline = build_outline_prompt(
            transcript, preflight, duration_seconds=30.0,
            transcript_language="english", genre_module="cinematic-storyboard",
        )
        self.assertNotIn("sub-8s", cinematic_outline)
        self.assertNotIn("shorter-than-8s", cinematic_outline)
        self.assertIn("sub-4s non-final", cinematic_outline)
        self.assertIn("COUNT FEASIBILITY", build_preflight_prompt(
            transcript, duration_seconds=30.0, transcript_language="english", genre_module="education",
        ))
        outline_prompt = build_outline_prompt(
            transcript, preflight, duration_seconds=30.0,
            transcript_language="english", genre_module="education",
        )
        self.assertIn("CADENCE CONSTRUCTION", outline_prompt)
        self.assertIn("transcript word boundary", outline_prompt)
        self.assertIn("target average 5.000s", outline_prompt)
        self.assertIn("planned node count as a target, not a hard minimum", outline_prompt)
        self.assertIn("merge adjacent source-related beats", outline_prompt)
        self.assertNotIn("preflight count is a committed minimum", outline_prompt)
        self.assertNotIn("short by even one node fails validation", outline_prompt)

    def test_pacing_issue_exposes_source_window_and_legal_boundaries(self) -> None:
        issues = _pacing_window_issues(
            [{"number": 1, "start_seconds": 0.0, "end_seconds": 10.5}],
            duration_seconds=20.0,
            genre="education",
            enforce_pacing=True,
            transcript_segments=[{
                "id": 4,
                "start_seconds": 0.0,
                "end_seconds": 10.5,
                "text": "A narrated sentence.",
                "words": [
                    {"start": 0.0, "end": 2.0, "word": "A"},
                    {"start": 2.0, "end": 4.0, "word": "narrated"},
                    {"start": 4.0, "end": 10.5, "word": "sentence"},
                ],
            }],
        )
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].offending_text["overlapping_source_segment_ids"], [4])
        self.assertIn(4.0, issues[0].offending_text["nearby_transcript_boundaries_seconds"])

    def test_pacing_uses_visible_wall_time_when_a_frame_holds_over_silence(self) -> None:
        issues = _pacing_window_issues(
            [
                {"number": 1, "start_seconds": 0.0, "end_seconds": 9.0},
                {"number": 2, "start_seconds": 9.0, "end_seconds": 18.0},
            ],
            duration_seconds=18.0,
            genre="education",
            enforce_pacing=True,
            transcript_segments=[
                {"id": 0, "start_seconds": 0.0, "end_seconds": 4.0, "text": "spoken"},
                {"id": 1, "start_seconds": 14.0, "end_seconds": 18.0, "text": "spoken"},
            ],
        )
        self.assertEqual(issues, [])

    def test_pacing_allows_only_a_provably_silent_tail_hold(self) -> None:
        issues = _pacing_window_issues(
            [{"number": 1, "start_seconds": 578.8, "end_seconds": 600.0}],
            duration_seconds=635.739138,
            genre="education",
            enforce_pacing=True,
            transcript_segments=[
                {"id": 82, "start_seconds": 569.21, "end_seconds": 581.13, "text": "spoken"},
                {"id": 83, "start_seconds": 581.13, "end_seconds": 587.59, "text": "spoken"},
                {"id": 84, "start_seconds": 600.0, "end_seconds": 604.76, "text": "next spoken"},
            ],
        )
        self.assertEqual(issues, [])

    def test_preflight_rejects_a_node_count_that_cannot_fit_the_cadence(self) -> None:
        with self.assertRaisesRegex(OutlineValidationError, "can contain at most 11 nodes"):
            validate_outline_preflight(
                {
                    "version": 1,
                    "title": "Impossible count",
                    "transcript_language": "english",
                    "sections": [{
                        "number": 1,
                        "title": "One section",
                        "start_seconds": 0.0,
                        "end_seconds": 80.0,
                        "planned_nodes": [f"beat {index}" for index in range(12)],
                    }],
                },
                duration_seconds=80.0,
                expected_language="english",
                genre="education",
                transcript_segments=[
                    {"id": 0, "start_seconds": 0.0, "end_seconds": 80.0, "text": "one continuous source"},
                ],
            )

    def test_preflight_reports_all_count_violations_and_repair_ranges_together(self) -> None:
        duration = 635.739
        section_durations = [90.0, 91.0, 91.0, 91.0, 91.0, 91.0, 37.12, 53.619]
        node_counts = [8, 9, 9, 9, 9, 9, 6, 5]
        sections = []
        cursor = 0.0
        for index, (section_duration, node_count) in enumerate(zip(section_durations, node_counts), 1):
            end = cursor + section_duration
            sections.append({
                "number": index,
                "title": f"Section {index}",
                "start_seconds": cursor,
                "end_seconds": end,
                "planned_nodes": [f"section {index} beat {beat}" for beat in range(1, node_count + 1)],
            })
            cursor = end
        preflight = {
            "version": 1,
            "title": "Count repair regression",
            "transcript_language": "english",
            "sections": sections,
        }
        transcript_segments = [{
            "id": 0,
            "start_seconds": 0.0,
            "end_seconds": duration,
            "text": "A source-backed transcript with multiple visual beats.",
        }]

        with self.assertRaises(OutlineValidationError) as caught:
            validate_outline_preflight(
                preflight,
                duration_seconds=duration,
                expected_language="english",
                genre="education",
                transcript_segments=transcript_segments,
            )

        issues = caught.exception.issues
        self.assertEqual(
            [issue.offending_text["section"] for issue in issues],
            [1, 7, 8],
        )
        self.assertIn("at least 9 nodes", issues[0].rule)
        self.assertIn("cannot commit more than 4 nodes", issues[1].rule)
        self.assertIn("at least 6 nodes", issues[2].rule)

        repair_prompt = build_preflight_repair_prompt(
            {"version": 1, "language": "english", "segments": transcript_segments},
            preflight,
            caught.exception,
            duration_seconds=duration,
            transcript_language="english",
            genre_module="education",
            transcript_segments=transcript_segments,
        )
        self.assertIn("REPAIR ALL COUNT ISSUES IN ONE PASS", repair_prompt)
        self.assertIn("section 1: 9–11 nodes", repair_prompt)
        self.assertIn("section 7: 4–4 nodes", repair_prompt)
        self.assertIn("section 8: 6–7 nodes", repair_prompt)

    def test_short_non_final_section_uses_the_feasible_cadence_floor(self) -> None:
        result = validate_outline_preflight(
            {
                "version": 1,
                "title": "Short section",
                "transcript_language": "english",
                "sections": [
                    {
                        "number": 1,
                        "title": "Short section",
                        "start_seconds": 0.0,
                        "end_seconds": 18.38,
                        "planned_nodes": ["beat 1", "beat 2"],
                    },
                    {
                        "number": 2,
                        "title": "Tail",
                        "start_seconds": 18.38,
                        "end_seconds": 30.0,
                        "planned_nodes": ["tail 1", "tail 2"],
                    },
                ],
            },
            duration_seconds=30.0,
            expected_language="english",
            genre="education",
            transcript_segments=[
                {"id": 0, "start_seconds": 0.0, "end_seconds": 30.0, "text": "source"},
            ],
        )
        self.assertEqual(len(result["sections"][0]["planned_nodes"]), 2)

    def test_render_context_persists_the_selected_duration_band(self) -> None:
        context = build_session_render_context(
            genre="education",
            transcript_language="english",
            duration_seconds=20 * 60,
        )
        self.assertEqual(context["frame_pacing"]["target_seconds"], 15.0)
        self.assertEqual(context["frame_pacing"]["maximum_seconds"], 15.0)
        self.assertIn("15 seconds", context["text"])

    def test_pacing_rejects_long_non_final_window_but_allows_final_tail(self) -> None:
        items = [
            {"number": 1, "start_seconds": 0.0, "end_seconds": 10.0},
            {"number": 2, "start_seconds": 10.0, "end_seconds": 20.0},
            {"number": 3, "start_seconds": 20.0, "end_seconds": 23.0},
        ]
        self.assertEqual(
            _pacing_window_issues(
                items,
                duration_seconds=323.0,
                genre="stick-figure",
                enforce_pacing=True,
            ),
            [],
        )
        broken = [
            {"number": 1, "start_seconds": 0.0, "end_seconds": 20.0},
            {"number": 2, "start_seconds": 20.0, "end_seconds": 30.0},
            {"number": 3, "start_seconds": 30.0, "end_seconds": 33.0},
        ]
        self.assertTrue(
            _pacing_window_issues(
                broken,
                duration_seconds=323.0,
                genre="stick-figure",
                enforce_pacing=True,
            )
        )

    def test_production_pacing_normalizer_never_retimes_transcript_bound_windows(self) -> None:
        candidate = {
            "sections": [{
                "number": 1,
                "start_seconds": 0.0,
                "end_seconds": 60.0,
                "nodes": [
                    {"id": "1.1", "start_seconds": 0.0, "end_seconds": 8.0},
                    {"id": "1.2", "start_seconds": 8.0, "end_seconds": 52.0},
                    {"id": "1.3", "start_seconds": 52.0, "end_seconds": 60.0},
                ],
            }],
        }
        normalized, repairs = normalise_outline_pacing_candidate(
            candidate,
            {"sections": [{"number": 1, "start_seconds": 0.0, "end_seconds": 60.0}]},
            duration_seconds=60.0,
            genre="education",
            transcript_segments=[
                {"id": 0, "start_seconds": 0.0, "end_seconds": 60.0, "text": "A bounded narration."},
            ],
        )
        self.assertEqual(normalized, candidate)
        self.assertEqual(repairs, [])

    def test_context_binding_rejects_wrong_segment_and_mid_word_cut(self) -> None:
        transcript = [
            {
                "id": 0,
                "start_seconds": 0.0,
                "end_seconds": 10.0,
                "text": "A person walks toward the door.",
                "words": [
                    {"word": "A", "start": 0.0, "end": 1.0},
                    {"word": "person", "start": 1.0, "end": 3.0},
                    {"word": "walks", "start": 3.0, "end": 5.0},
                    {"word": "toward", "start": 5.0, "end": 7.0},
                    {"word": "the", "start": 7.0, "end": 8.0},
                    {"word": "door", "start": 8.0, "end": 10.0},
                ],
            },
            {"id": 1, "start_seconds": 10.0, "end_seconds": 20.0, "text": "The door opens.", "words": []},
        ]
        issues = _transcript_window_issues(
            [{"number": 1, "start_seconds": 0.0, "end_seconds": 6.0, "source_segment_ids": [1]}],
            transcript_segments=transcript,
            duration_seconds=20.0,
        )
        self.assertGreaterEqual(len(issues), 2)
        mid_word = next(issue for issue in issues if "inside a spoken word" in issue.rule)
        self.assertEqual(mid_word.offending_text["boundary_seconds"], 6.0)
        self.assertIn(5.0, mid_word.offending_text["nearest_legal_transcript_boundaries_seconds"])
        self.assertIn(7.0, mid_word.offending_text["nearest_legal_transcript_boundaries_seconds"])

    def test_outline_clock_is_compiled_to_word_boundaries_and_exact_cadence(self) -> None:
        words = [
            {"word": f"w{index}", "start": float(index), "end": float(index + 1)}
            for index in range(30)
        ]
        nodes = [
            ("1.1", {"title": "Beat one"}, 0.0, 9.4),
            ("1.2", {"title": "Beat two"}, 9.4, 19.4),
            ("1.3", {"title": "Beat three"}, 19.4, 30.0),
        ]

        compiled = _retime_outline_nodes_to_cadence(
            nodes,
            transcript_segments=[{
                "id": 0,
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "words": words,
            }],
            duration_seconds=30.0,
            minimum_seconds=8.0,
            maximum_seconds=10.0,
            allow_short_final_tail=False,
        )

        self.assertEqual([(start, end) for _, _, start, end in compiled], [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0)])
        self.assertTrue(all(8.0 <= end - start <= 10.0 for _, _, start, end in compiled))

    def test_outline_clock_repairs_cuts_more_than_two_seconds_from_model_targets(self) -> None:
        words = [
            {"word": f"w{index}", "start": float(index), "end": float(index + 1)}
            for index in range(30)
        ]
        nodes = [
            ("1.1", {"title": "Beat one"}, 0.0, 14.0),
            ("1.2", {"title": "Beat two"}, 14.0, 24.0),
            ("1.3", {"title": "Beat three"}, 24.0, 30.0),
        ]

        compiled = _retime_outline_nodes_to_cadence(
            nodes,
            transcript_segments=[{
                "id": 0,
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "words": words,
            }],
            duration_seconds=30.0,
            minimum_seconds=8.0,
            maximum_seconds=10.0,
            allow_short_final_tail=False,
        )

        self.assertEqual(
            [(start, end) for _, _, start, end in compiled],
            [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0)],
        )

    def test_cadence_repair_merges_excess_beats_without_dropping_key_points(self) -> None:
        words = [
            {"word": f"w{index}", "start": float(index), "end": float(index + 1)}
            for index in range(30)
        ]
        nodes = [
            (
                f"1.{index + 1}",
                {"title": f"Beat {index + 1}", "key_points": [f"fact-{index}-a", f"fact-{index}-b"],
                 "speaker_note": "", "template": "split_teach", "narrative_role": "explanation",
                 "source_segment_ids": []},
                float(index * 7.5), float((index + 1) * 7.5),
            )
            for index in range(4)
        ]

        compiled = _retime_outline_nodes_to_cadence(
            nodes,
            transcript_segments=[{
                "id": 0,
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "words": words,
            }],
            duration_seconds=30.0,
            minimum_seconds=8.0,
            maximum_seconds=10.0,
            allow_short_final_tail=False,
            minimum_node_count=3,
            maximum_key_points=4,
        )

        self.assertEqual(len(compiled), 3)
        self.assertTrue(all(8.0 <= end - start <= 10.0 for _, _, start, end in compiled))
        retained_facts = [point for _, node, _, _ in compiled for point in node["key_points"]]
        self.assertEqual(set(retained_facts), {
            f"fact-{index}-{side}" for index in range(4) for side in ("a", "b")
        })

    def test_silent_only_outline_node_holds_previous_frame_without_breaking_cadence_timeline(self) -> None:
        transcript = [
            {"id": 0, "start_seconds": 0.0, "end_seconds": 8.0, "text": "The first spoken beat."},
            {"id": 1, "start_seconds": 10.0, "end_seconds": 20.0, "text": "The next spoken beat."},
            {"id": 2, "start_seconds": 20.0, "end_seconds": 30.0, "text": "The final spoken beat."},
        ]
        nodes = [
            {"id": "first", "start_seconds": 0.0, "end_seconds": 8.0},
            {"id": "silence", "start_seconds": 8.0, "end_seconds": 10.0},
            {"id": "next", "start_seconds": 10.0, "end_seconds": 20.0},
            {"id": "final", "start_seconds": 20.0, "end_seconds": 30.0},
        ]

        normalized, removed, _collapsed = _canonicalize_outline_section_nodes(
            nodes,
            section_number=1,
            section_start=0.0,
            section_end=30.0,
            duration_seconds=30.0,
            transcript_segments=transcript,
            merge_silent_gaps=True,
        )

        self.assertEqual(removed, 1)
        self.assertEqual([item[0] for item in normalized], ["1.1", "1.3", "1.4"])
        self.assertEqual((normalized[0][2], normalized[0][3]), (0.0, 10.0))
        self.assertEqual((normalized[1][2], normalized[1][3]), (10.0, 20.0))

    def test_cadence_retimes_word_cuts_before_silent_slot_is_removed(self) -> None:
        duration = 82.9
        transcript = []
        for spoken_start, spoken_end in ((0.0, 51.49), (64.76, duration)):
            cursor = spoken_start
            while cursor < spoken_end - 1e-6:
                word_end = min(spoken_end, cursor + 1.2)
                transcript.append({
                    "id": len(transcript),
                    "start_seconds": round(cursor, 6),
                    "end_seconds": round(word_end, 6),
                    "text": "spoken source words",
                    "words": [{"start": round(cursor, 6), "end": round(word_end, 6), "word": "spoken"}],
                })
                cursor = word_end

        raw_nodes = [{
            "id": f"6.{index + 1}",
            "title": f"Beat {index + 1}",
            "start_seconds": round(duration * index / 9, 6),
            "end_seconds": round(duration * (index + 1) / 9, 6),
            "key_points": [f"Source fact {index + 1}.", f"Its related detail {index + 1}."],
            "speaker_note": "",
            "template": "split_teach",
            "narrative_role": "explanation",
            "source_segment_ids": [],
        } for index in range(9)]
        raw_nodes[0]["template"] = "hero"
        raw_nodes[-1]["template"] = "hero"

        canonical, removed, _collapsed = _canonicalize_outline_section_nodes(
            raw_nodes,
            section_number=6,
            section_start=0.0,
            section_end=duration,
            duration_seconds=duration,
            transcript_segments=transcript,
            merge_silent_gaps=True,
            preserve_silence_only_nodes=True,
        )
        self.assertEqual(removed, 0, "keep cadence candidates until legal spoken cuts can be scheduled")
        retimed = _retime_outline_nodes_to_cadence(
            canonical,
            transcript_segments=transcript,
            duration_seconds=duration,
            minimum_seconds=8.0,
            maximum_seconds=10.0,
            allow_short_final_tail=False,
            minimum_node_count=9,
            preserve_bookends=True,
        )

        self.assertEqual(len(retimed), 9)
        legal_cuts = {
            0.0, duration,
            *(float(segment["start_seconds"]) for segment in transcript),
            *(float(segment["end_seconds"]) for segment in transcript),
        }
        long_silent_tails = 0
        for index, (_node_id, _node, start, end) in enumerate(retimed):
            span = end - start
            overlapping = [
                segment for segment in transcript
                if segment["end_seconds"] > start and segment["start_seconds"] < end
            ]
            self.assertTrue(overlapping)
            if span > 10.0:
                long_silent_tails += 1
                latest_spoken_end = max(min(end, segment["end_seconds"]) for segment in overlapping)
                self.assertLessEqual(latest_spoken_end - start, 10.0)
                self.assertFalse(any(
                    segment["start_seconds"] < end and segment["end_seconds"] > latest_spoken_end
                    for segment in transcript
                ))
            else:
                self.assertGreaterEqual(span, 8.0)
            if index:
                self.assertIn(start, legal_cuts)
        self.assertEqual(long_silent_tails, 1)

        preflight = [{
            "number": 1,
            "title": "Spoken topic with a long pause",
            "start_seconds": 0.0,
            "end_seconds": duration,
            "planned_nodes": [f"Beat {index + 1}" for index in range(9)],
        }]
        outline = validate_outline(
            {
                "version": 1,
                "title": "Spoken topic with a long pause",
                "transcript_language": "english",
                "preflight": preflight,
                "sections": [{
                    "number": 1,
                    "title": "Provider section",
                    "start_seconds": 0.0,
                    "end_seconds": duration,
                    "nodes": raw_nodes,
                }],
            },
            duration_seconds=duration,
            segment_ids=range(len(transcript)),
            expected_language="english",
            enforce_pacing=True,
            genre="education",
            transcript_segments=transcript,
        )
        self.assertEqual(len(outline["sections"][0]["nodes"]), 9)
        self.assertTrue(all(node["source_segment_ids"] for node in outline["sections"][0]["nodes"]))

    def test_infeasible_word_cut_count_reports_first_preflight_supported_count(self) -> None:
        duration = 89.57
        transcript = []
        for start in range(0, 81, 9):
            end = float(start + 9)
            transcript.append({
                "id": len(transcript),
                "start_seconds": float(start),
                "end_seconds": end,
                "text": "one spoken word",
                "words": [{"start": float(start), "end": end, "word": "spoken"}],
            })
        transcript.append({
            "id": len(transcript),
            "start_seconds": 81.0,
            "end_seconds": duration,
            "text": "one final spoken word",
            "words": [{"start": 81.0, "end": duration, "word": "final"}],
        })

        def candidates(count: int) -> list[tuple[str, dict, float, float]]:
            return [
                (
                    f"5.{index + 1}",
                    {"key_points": ["Source fact A.", "Source fact B."], "speaker_note": ""},
                    duration * index / count,
                    duration * (index + 1) / count,
                )
                for index in range(count)
            ]

        with self.assertRaises(OutlineValidationError) as caught:
            _retime_outline_nodes_to_cadence(
                candidates(9),
                transcript_segments=transcript,
                duration_seconds=duration,
                minimum_seconds=8.0,
                maximum_seconds=10.0,
                allow_short_final_tail=False,
                minimum_node_count=9,
                maximum_feasible_node_count=11,
                section_number=5,
            )
        issue = caught.exception.issues[0]
        self.assertEqual(issue.field, "cadence_node_count")
        self.assertEqual(issue.offending_text["required_node_count"], 10)
        self.assertEqual(issue.offending_text["preflight_target_node_count"], 11)
        repair_prompt = build_outline_repair_prompt(
            {"version": 1, "language": "english", "segments": transcript},
            {"sections": [{
                "number": 5,
                "title": "Five",
                "start_seconds": 0.0,
                "end_seconds": duration,
                "planned_nodes": [f"beat {index}" for index in range(11)],
            }]},
            {"version": 1, "sections": []},
            caught.exception,
            duration_seconds=duration,
            transcript_language="english",
            genre_module="education",
        )
        self.assertIn("the smallest timing-feasible count is 10", repair_prompt)
        self.assertIn("Return at least 10 distinct source-backed nodes in section 5", repair_prompt)

        feasible = _retime_outline_nodes_to_cadence(
            candidates(10),
            transcript_segments=transcript,
            duration_seconds=duration,
            minimum_seconds=8.0,
            maximum_seconds=10.0,
            allow_short_final_tail=False,
            minimum_node_count=9,
            maximum_feasible_node_count=11,
            section_number=5,
        )
        self.assertEqual(len(feasible), 10)
        self.assertTrue(all(8.0 <= end - start <= 10.0 for _node_id, _node, start, end in feasible))

    def test_committed_preflight_rebuilds_mismatched_provider_section_grouping(self) -> None:
        facts = [
            ("Rain fills the channel and runoff moves downstream.", ["Rain fills the channel.", "Runoff moves downstream."]),
            ("Water leaves the channel and enters the river.", ["Water leaves the channel.", "It enters the river."]),
            ("The river carries water and reaches the plains.", ["The river carries water.", "It reaches the plains."]),
            ("The river flows north and passes the valley.", ["The river flows north.", "It passes the valley."]),
            ("A tributary joins the river and adds more water.", ["A tributary joins the river.", "It adds more water."]),
            ("The river empties into the lake and ends its route.", ["The river empties into the lake.", "That is the end of its route."]),
        ]
        transcript = [
            {"id": index, "start_seconds": float(index * 10), "end_seconds": float((index + 1) * 10), "text": text}
            for index, (text, _points) in enumerate(facts)
        ]
        preflight = [
            {
                "number": 1, "title": "Rain and the channel", "start_seconds": 0.0,
                "end_seconds": 30.0, "planned_nodes": ["Rain", "Channel", "River"],
            },
            {
                "number": 2, "title": "The river and lake", "start_seconds": 30.0,
                "end_seconds": 60.0, "planned_nodes": ["Northward flow", "Tributary", "Lake"],
            },
        ]

        def node(identifier: str, title: str, start: float, end: float, points: list[str], template: str) -> dict:
            return {
                "id": identifier,
                "title": title,
                "start_seconds": start,
                "end_seconds": end,
                "narrative_role": "setup" if start == 0 else "explanation",
                "key_points": points,
                "speaker_note": "",
                "template": template,
                "source_segment_ids": [],
            }

        candidate = {
            "version": 1,
            "title": "River sequence",
            "transcript_language": "english",
            "preflight": preflight,
            "sections": [{
                "number": 1,
                "title": "Provider regrouped both source beats",
                "start_seconds": 0.0,
                "end_seconds": 60.0,
                "nodes": [
                    node(
                        f"1.{index + 1}", text.split(" and ")[0],
                        float(index * 10), float((index + 1) * 10), points,
                        "hero" if index in (0, len(facts) - 1) else "split_teach",
                    )
                    for index, (text, points) in enumerate(facts)
                ],
            }],
        }

        normalized, repairs = canonicalize_outline_sections(
            candidate, preflight,
        )
        self.assertEqual(len(repairs), 1)
        self.assertEqual(len(normalized["sections"]), 2)
        self.assertEqual(sum(len(section["nodes"]) for section in normalized["sections"]), 6)
        self.assertTrue(repairs[0]["node_timestamps_preserved"])
        self.assertEqual(
            [
                (node["start_seconds"], node["end_seconds"])
                for section in normalized["sections"]
                for node in section["nodes"]
            ],
            [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0),
             (30.0, 40.0), (40.0, 50.0), (50.0, 60.0)],
        )

        validated = validate_outline(
            normalized,
            duration_seconds=60.0,
            segment_ids=list(range(6)),
            expected_language="english",
            genre="education",
            enforce_pacing=True,
            transcript_segments=transcript,
        )
        self.assertEqual([section["title"] for section in validated["sections"]], [
            "Rain and the channel", "The river and lake",
        ])

    def test_section_canonicalization_preserves_transcript_aligned_provider_timestamps(self) -> None:
        preflight = [{
            "number": 1,
            "title": "Three spoken beats",
            "start_seconds": 0.0,
            "end_seconds": 30.0,
            "planned_nodes": ["first", "second", "third"],
        }]
        candidate = {
            "sections": [{
                "number": 1,
                "title": "Provider title",
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "nodes": [
                    {"id": "1.1", "start_seconds": 0.0, "end_seconds": 16.0},
                    {"id": "1.2", "start_seconds": 16.0, "end_seconds": 19.0},
                    {"id": "1.3", "start_seconds": 19.0, "end_seconds": 30.0},
                ],
            }],
        }

        normalized, repairs = canonicalize_outline_sections(
            candidate, preflight,
        )

        self.assertEqual(repairs, [])
        self.assertEqual(
            [(node["start_seconds"], node["end_seconds"])
             for node in normalized["sections"][0]["nodes"]],
            [(0.0, 16.0), (16.0, 19.0), (19.0, 30.0)],
        )

    def test_outline_may_merge_preflight_targets_when_final_partition_meets_cadence(self) -> None:
        transcript = [
            {"id": 0, "start_seconds": 0.0, "end_seconds": 10.0, "text": "The first source fact."},
            {"id": 1, "start_seconds": 10.0, "end_seconds": 20.0, "text": "Two related source facts."},
            {"id": 2, "start_seconds": 20.0, "end_seconds": 30.0, "text": "The final source fact."},
        ]

        def node(identifier: str, title: str, start: float, end: float, template: str, points: list[str]) -> dict:
            return {
                "id": identifier,
                "title": title,
                "start_seconds": start,
                "end_seconds": end,
                "narrative_role": "explanation",
                "key_points": points,
                "speaker_note": "",
                "template": template,
                "source_segment_ids": [],
            }

        outline = {
            "version": 1,
            "title": "Merged cadence beat",
            "transcript_language": "english",
            "preflight": [{
                "number": 1,
                "title": "Three legal frames from four targets",
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "planned_nodes": ["first", "related fact A", "related fact B", "final"],
            }],
            "sections": [{
                "number": 1,
                "title": "Three legal frames from four targets",
                "start_seconds": 0.0,
                "end_seconds": 30.0,
                "nodes": [
                    node("1.1", "First", 0.0, 10.0, "hero", ["The first source fact.", "Its direct implication."]),
                    node("1.2", "Related facts A and B", 10.0, 20.0, "split_teach", ["Related source fact A.", "Related source fact B."]),
                    node("1.3", "Final", 20.0, 30.0, "hero", ["The final source fact.", "Its direct implication."]),
                ],
            }],
        }

        normalized = validate_outline(
            outline,
            duration_seconds=30.0,
            segment_ids=[0, 1, 2],
            expected_language="english",
            genre="education",
            enforce_pacing=True,
            transcript_segments=transcript,
        )

        self.assertEqual(len(normalized["sections"][0]["nodes"]), 3)
        self.assertEqual(normalized["sections"][0]["nodes"][1]["key_points"], [
            "Related source fact A.", "Related source fact B.",
        ])

    def test_eqyz6537_window_is_reproduced_then_canonicalized_from_timestamps(self) -> None:
        # These are the transcript timings and IDs shown in the failed
        # production session's validator payload. The provider declared [58,
        # 59] for node 5.1 while the final interval also overlapped 60.
        transcript = [
            {"id": 58, "start_seconds": 478.43, "end_seconds": 479.97, "text": "हाँ, कला और संस्रिति."},
            {"id": 59, "start_seconds": 480.0, "end_seconds": 486.72, "text": "आर्थित और संस्कृति ... ये हमारी पांचवी गलती है."},
            {"id": 60, "start_seconds": 486.72, "end_seconds": 493.759999, "text": "हाँ, कला, संस्कृति ... जैसे पिथोरा आर्थ."},
        ]
        rejected = {
            "outline_node_id": "5.1",
            "start_seconds": 478.43,
            "end_seconds": 486.90,
            "source_segment_ids": [58, 59],
        }
        self.assertEqual(
            [issue.as_dict() for issue in _transcript_window_issues(
                [rejected], transcript_segments=transcript, duration_seconds=635.739138,
            )],
            [{
                "node_id": "5.1",
                "field": "timestamps",
                "rule": "the frame must declare exactly the transcript segments overlapping its timestamp window",
                "offending_text": {
                    "declared_source_segment_ids": [58, 59],
                    "overlapping_source_segment_ids": [58, 59, 60],
                },
            }],
        )
        repaired = dict(rejected)
        self.assertEqual(
            _canonicalize_transcript_window_ids(
                [repaired], transcript_segments=transcript, duration_seconds=635.739138,
            ),
            [],
        )
        self.assertEqual(repaired["source_segment_ids"], [58, 59, 60])
        self.assertEqual(
            _transcript_window_issues(
                [repaired], transcript_segments=transcript, duration_seconds=635.739138,
            ),
            [],
        )

    def test_silent_gap_is_not_promoted_to_a_visual_node(self) -> None:
        # EQYZ6537 contains this exact kind of pause: segment 38 ends at
        # 288.64s and the next spoken segment starts at 304.25s.  The old
        # contract forced a node into that gap and blocked Stage 1.
        transcript = [
            {"id": 0, "start_seconds": 0.0, "end_seconds": 10.0, "text": "first spoken beat"},
            {"id": 1, "start_seconds": 25.0, "end_seconds": 45.0, "text": "second spoken beat"},
        ]
        gap_window = {
            "outline_node_id": "1.2",
            "start_seconds": 10.0,
            "end_seconds": 25.0,
            "source_segment_ids": [],
        }
        self.assertTrue(
            _canonicalize_transcript_window_ids(
                [gap_window], transcript_segments=transcript, duration_seconds=45.0,
            )
        )
        outline = validate_outline(
            {
                "version": 1,
                "title": "Gap-aware outline",
                "transcript_language": "english",
                "preflight": [{
                    "number": 1,
                    "title": "One section",
                    "start_seconds": 0.0,
                    "end_seconds": 45.0,
                    "planned_nodes": ["first", "second", "third", "fourth", "fifth"],
                }],
                "sections": [{
                    "number": 1,
                    "title": "One section",
                    "start_seconds": 0.0,
                    "end_seconds": 45.0,
                    "nodes": [
                        {"id": "1.1", "title": "First", "start_seconds": 0.0, "end_seconds": 10.0, "narrative_role": "setup", "key_points": ["first", "beat"], "speaker_note": "", "template": "hero", "source_segment_ids": [0]},
                        {"id": "1.2", "title": "Second", "start_seconds": 25.0, "end_seconds": 30.0, "narrative_role": "explanation", "key_points": ["second", "beat"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [1]},
                        {"id": "1.3", "title": "Third", "start_seconds": 30.0, "end_seconds": 34.0, "narrative_role": "explanation", "key_points": ["third", "beat"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [1]},
                        {"id": "1.4", "title": "Fourth", "start_seconds": 34.0, "end_seconds": 38.0, "narrative_role": "explanation", "key_points": ["fourth", "beat"], "speaker_note": "", "template": "split_teach", "source_segment_ids": [1]},
                        {"id": "1.5", "title": "Fifth", "start_seconds": 38.0, "end_seconds": 45.0, "narrative_role": "closing", "key_points": ["fifth", "beat"], "speaker_note": "", "template": "hero", "source_segment_ids": [1]},
                    ],
                }],
            },
            duration_seconds=45.0,
            segment_ids=[0, 1],
            expected_language="english",
            genre="education",
            transcript_segments=transcript,
            enforce_pacing=False,
        )
        self.assertEqual(outline["sections"][0]["start_seconds"], 0.0)
        self.assertEqual(outline["sections"][0]["end_seconds"], 45.0)
        self.assertEqual(outline["sections"][0]["nodes"][0]["end_seconds"], 25.0)
        self.assertEqual(outline["sections"][0]["nodes"][1]["start_seconds"], 25.0)
        self.assertNotIn("silent_gap_intervals", outline)

    def test_outline_drops_provider_node_that_is_entirely_inside_silence(self) -> None:
        transcript = [
            {"id": 0, "start_seconds": 0.0, "end_seconds": 10.0, "text": "first spoken beat"},
            {"id": 1, "start_seconds": 25.0, "end_seconds": 45.0, "text": "second spoken beat"},
        ]

        def node(identifier: str, start: float, end: float, title: str, role: str, template: str) -> dict:
            return {
                "id": identifier,
                "title": title,
                "start_seconds": start,
                "end_seconds": end,
                "narrative_role": role,
                "key_points": ["source fact one", "source fact two"],
                "speaker_note": "",
                "template": template,
                "source_segment_ids": [0] if start < 10 else [1],
            }

        outline = validate_outline(
            {
                "version": 1,
                "title": "Silence node removal",
                "transcript_language": "english",
                "preflight": [{
                    "number": 1,
                    "title": "One section",
                    "start_seconds": 0.0,
                    "end_seconds": 45.0,
                    "planned_nodes": ["first", "pause", "second", "third", "fourth", "final"],
                }],
                "sections": [{
                    "number": 1,
                    "title": "One section",
                    "start_seconds": 0.0,
                    "end_seconds": 45.0,
                    "nodes": [
                        node("1.1", 0.0, 10.0, "First", "setup", "hero"),
                        node("1.2", 10.0, 25.0, "Invented pause", "transition", "split_teach"),
                        node("1.3", 25.0, 30.0, "Second", "explanation", "split_teach"),
                        node("1.4", 30.0, 35.0, "Third", "explanation", "split_teach"),
                        node("1.5", 35.0, 40.0, "Fourth", "explanation", "split_teach"),
                        node("1.6", 40.0, 45.0, "Final", "closing", "hero"),
                    ],
                }],
            },
            duration_seconds=45.0,
            segment_ids=[0, 1],
            expected_language="english",
            genre="education",
            transcript_segments=transcript,
            enforce_pacing=False,
        )

        self.assertEqual(outline["silence_only_nodes_removed"], 1)
        self.assertEqual(
            [node["title"] for node in outline["sections"][0]["nodes"]],
            ["First", "Second", "Third", "Fourth", "Final"],
        )
        self.assertEqual(outline["silent_gap_intervals"], [{"start_seconds": 10.0, "end_seconds": 25.0}])
        revalidated = validate_outline(
            outline,
            duration_seconds=45.0,
            segment_ids=[0, 1],
            expected_language="english",
            genre="education",
            transcript_segments=transcript,
            enforce_pacing=False,
        )
        self.assertEqual(
            revalidated["canonicalization"],
            outline["canonicalization"],
        )

    def test_outline_canonicalization_provenance_makes_duplicate_start_normalization_idempotent(self) -> None:
        transcript = [{"id": 0, "start_seconds": 0.0, "end_seconds": 24.0, "text": "one spoken fact"}]

        def node(identifier: str, start: float, end: float, title: str, template: str) -> dict:
            return {
                "id": identifier,
                "title": title,
                "start_seconds": start,
                "end_seconds": end,
                "narrative_role": "setup" if title == "First" else "closing" if title == "Final" else "explanation",
                "key_points": ["source fact one", "source fact two"],
                "speaker_note": "",
                "template": template,
                "source_segment_ids": [0],
            }

        raw = {
            "version": 1,
            "title": "Duplicate start normalization",
            "transcript_language": "english",
            "preflight": [{
                "number": 1,
                "title": "One section",
                "start_seconds": 0.0,
                "end_seconds": 24.0,
                "planned_nodes": ["first", "second", "final"],
            }],
            "sections": [{
                "number": 1,
                "title": "One section",
                "start_seconds": 0.0,
                "end_seconds": 24.0,
                "nodes": [
                    node("1.1", 0.0, 8.0, "First", "hero"),
                    node("1.2", 8.0, 16.0, "Duplicate start", "split_teach"),
                    node("1.3", 8.0, 24.0, "Final", "hero"),
                ],
            }],
        }
        normalized = validate_outline(
            raw,
            duration_seconds=24.0,
            segment_ids=[0],
            expected_language="english",
            genre="education",
            transcript_segments=transcript,
            enforce_pacing=False,
        )
        self.assertEqual(normalized["canonicalization"]["collapsed_timeline_nodes_by_section"], [1])
        revalidated = validate_outline(
            normalized,
            duration_seconds=24.0,
            segment_ids=[0],
            expected_language="english",
            genre="education",
            transcript_segments=transcript,
            enforce_pacing=False,
        )
        self.assertEqual(
            revalidated["sections"][0]["nodes"],
            normalized["sections"][0]["nodes"],
        )

    def test_plan_holds_previous_frame_over_a_transcript_silence(self) -> None:
        transcript = [
            {"id": 0, "start_seconds": 0.0, "end_seconds": 10.0, "text": "first spoken beat"},
            {"id": 1, "start_seconds": 25.0, "end_seconds": 45.0, "text": "second spoken beat"},
        ]

        def slide(number: int, start: float, end: float, source_id: int) -> dict:
            return {
                "number": number,
                "outline_node_id": f"1.{number}",
                "start_seconds": start,
                "end_seconds": end,
                "topic": f"beat {number}",
                "narrative_purpose": "source-backed beat",
                "template": "full_scene",
                "on_image_text": {
                    "heading": f"Beat {number}",
                    "description": "The scene follows the spoken source.",
                    "key_points": ["A source-backed beat."],
                    "keywords": [],
                    "bullet_icon_concepts": [],
                    "speaker_note": "",
                },
                "scene_subject": "A source-backed real scene holds the narrated action in a coherent place.",
                "metaphor": {"name": "direct scene", "visual_logic": "The real action carries the source meaning."},
                "diegetic_annotations": [],
                "embedded_artifact": {"kind": "none", "items": []},
                "text_box_region": "none",
                "source_segment_ids": [source_id],
            }

        plan = validate_plan(
            {
                "version": 2,
                "title": "Gap-aware plan",
                "transcript_language": "english",
                "genre": "cinematic-storyboard",
                "coverage_policy": {"mode": "continuous", "description": "source-backed coverage"},
                "slides": [slide(1, 0.0, 10.0, 0), slide(2, 25.0, 45.0, 1)],
            },
            duration_seconds=45.0,
            segment_ids=[0, 1],
            expected_language="english",
            genre="cinematic-storyboard",
            transcript_segments=transcript,
            enforce_pacing=False,
            compile_image_prompts=False,
        )
        self.assertEqual(plan["coverage_policy"]["mode"], "hold_last")
        self.assertEqual(plan["slides"][0]["end_seconds"], 25.0)
        self.assertEqual(plan["slides"][0]["source_segment_ids"], [0])

    def test_outline_path_persists_timestamp_derived_ids_not_provider_ids(self) -> None:
        transcript = [
            {"id": 58, "start_seconds": 0.0, "end_seconds": 4.0, "text": "first"},
            {"id": 59, "start_seconds": 4.0, "end_seconds": 8.0, "text": "second"},
            {"id": 60, "start_seconds": 8.0, "end_seconds": 10.0, "text": "third"},
        ]

        def node(identifier: str, start: float, end: float, template: str, ids: list[int]) -> dict:
            return {
                "id": identifier,
                "title": identifier,
                "start_seconds": start,
                "end_seconds": end,
                "narrative_role": "explanation",
                "key_points": ["fact one", "fact two"],
                "speaker_note": "",
                "template": template,
                "source_segment_ids": ids,
            }

        normalized = validate_outline(
            {
                "version": 1,
                "title": "Timestamp authority",
                "transcript_language": "english",
                "preflight": [{
                    "number": 1,
                    "title": "Section",
                    "start_seconds": 0.0,
                    "end_seconds": 10.0,
                    "planned_nodes": ["a", "b", "c"],
                }],
                "sections": [{
                    "number": 1,
                    "title": "Section",
                    "start_seconds": 0.0,
                    "end_seconds": 10.0,
                    "nodes": [
                        node("1.1", 0.0, 8.1, "hero", [58, 59]),
                        node("1.2", 8.1, 9.0, "split_teach", [60]),
                        node("1.3", 9.0, 10.0, "hero", [60]),
                    ],
                }],
            },
            duration_seconds=10.0,
            segment_ids=[58, 59, 60],
            expected_language="english",
            genre="education",
            transcript_segments=transcript,
            enforce_pacing=False,
        )
        self.assertEqual(
            normalized["sections"][0]["nodes"][0]["source_segment_ids"],
            [58, 59, 60],
        )

    def test_plan_path_persists_the_same_timestamp_derived_projection(self) -> None:
        normalized = validate_plan(
            {
                "version": 2,
                "title": "Timestamp authority",
                "transcript_language": "english",
                "genre": "cinematic-storyboard",
                "coverage_policy": {"mode": "continuous", "description": "one source window"},
                "slides": [{
                    "number": 1,
                    "outline_node_id": "1.1",
                    "start_seconds": 0.0,
                    "end_seconds": 10.0,
                    "topic": "one narrated beat",
                    "narrative_purpose": "source-grounded beat",
                    "template": "full_scene",
                    "on_image_text": {
                        "heading": "A quiet beat",
                        "description": "The scene holds one source-grounded action.",
                        "key_points": ["A person performs the action."],
                        "keywords": [],
                        "bullet_icon_concepts": [],
                        "speaker_note": "",
                    },
                    "scene_subject": "A person performs one clearly visible action in a real room with a table.",
                    "metaphor": {
                        "name": "direct action",
                        "visual_logic": "The action itself carries the source meaning.",
                    },
                    "diegetic_annotations": [],
                    "embedded_artifact": {"kind": "none", "items": []},
                    "text_box_region": "none",
                    "source_segment_ids": [58],
                }],
            },
            duration_seconds=10.0,
            segment_ids=[58, 59, 60],
            expected_language="english",
            genre="cinematic-storyboard",
            transcript_segments=[
                {"id": 58, "start_seconds": 0.0, "end_seconds": 4.0, "text": "first"},
                {"id": 59, "start_seconds": 4.0, "end_seconds": 8.0, "text": "second"},
                {"id": 60, "start_seconds": 8.0, "end_seconds": 10.0, "text": "third"},
            ],
            compile_image_prompts=False,
        )
        self.assertEqual(normalized["slides"][0]["source_segment_ids"], [58, 59, 60])


if __name__ == "__main__":
    unittest.main()
