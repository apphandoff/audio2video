from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

from backend.schemas import _has_misleading_literal_metaphor, ascii_digits
from backend.stage2_acceptance import stage2_acceptance_report

TEST_ROOT = Path(__file__).resolve().parent
if str(TEST_ROOT) not in sys.path:
    sys.path.insert(0, str(TEST_ROOT))
from acceptance_v1_probe import build_case


class Stage2AcceptanceGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _transcript, context, plan, image_map = build_case()
        cls.context = context
        cls.plan = plan
        cls.image_map = image_map

    def test_fresh_deck_passes_and_reports_root_metrics(self) -> None:
        report = stage2_acceptance_report(
            self.image_map,
            genre_module_context=str(self.plan["genre_module_context"]),
            baseline_prompts=["x" * 11485] * 43,
        )
        self.assertEqual(report["status"], "pass")
        self.assertGreaterEqual(report["prompt_lengths"]["reduction_percent"], 25)
        self.assertEqual(report["genre_module"]["duplicated_verbatim_per_slide"], 0)
        self.assertLessEqual(report["palette_distribution"]["max_count"], report["palette_distribution"]["dominant_limit"])
        self.assertEqual(report["duration_policy"]["outlier_count"], 0)

    def test_gate_catches_a_long_static_span(self) -> None:
        image_map = copy.deepcopy(self.image_map)
        image_map["slides"][6]["end_seconds"] = 100.0
        report = stage2_acceptance_report(image_map)
        self.assertEqual(report["status"], "fail")
        self.assertIn("duration_outliers", {item["code"] for item in report["blocking_issues"]})

    def test_real_silent_hold_tails_do_not_trip_the_static_cadence_gate(self) -> None:
        image_map = {
            "genre": "education",
            "audio_duration_seconds": 635.739138,
            "request_key": "source-bound-regression",
            "transcript_sha256": "a" * 64,
            "slides": [
                {
                    "number": 32, "start_seconds": 288.28, "end_seconds": 304.27,
                    "template": "split_teach", "palette": {"id": "night"},
                    "image_prompt": "source-backed slide 32",
                },
                {
                    "number": 58, "start_seconds": 531.02, "end_seconds": 544.729996,
                    "template": "split_teach", "palette": {"id": "night"},
                    "image_prompt": "source-backed slide 58",
                },
            ],
        }
        transcript_segments = [
            {"id": 59, "start_seconds": 282.28, "end_seconds": 288.46},
            {"id": 117, "start_seconds": 531.02, "end_seconds": 534.02},
        ]

        report = stage2_acceptance_report(
            image_map,
            require_render_context=False,
            transcript_segments=transcript_segments,
        )

        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["duration_policy"]["outlier_count"], 0)

    def test_speech_extending_past_cadence_still_fails_the_gate(self) -> None:
        image_map = {
            "genre": "education",
            "audio_duration_seconds": 635.739138,
            "request_key": "source-bound-regression",
            "transcript_sha256": "a" * 64,
            "slides": [{
                "number": 1, "start_seconds": 288.28, "end_seconds": 304.27,
                "template": "split_teach", "palette": {"id": "night"},
                "image_prompt": "continuous source speech",
            }],
        }
        report = stage2_acceptance_report(
            image_map,
            require_render_context=False,
            transcript_segments=[{"id": 59, "start_seconds": 288.28, "end_seconds": 304.27}],
        )

        self.assertEqual(report["status"], "fail")
        self.assertIn("duration_outliers", {item["code"] for item in report["blocking_issues"]})

    def test_gate_catches_verbatim_module_repetition(self) -> None:
        image_map = copy.deepcopy(self.image_map)
        module = str(self.plan["genre_module_context"])
        image_map["slides"][1]["image_prompt"] += "\n" + module
        report = stage2_acceptance_report(image_map, genre_module_context=module)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["genre_module"]["duplicated_verbatim_per_slide"], 1)

    def test_physical_fidelity_allows_only_source_framed_analogy(self) -> None:
        literal = {
            "topic": "Gas mixture",
            "narrative_purpose": "Explain composition",
            "on_image_text": {"heading": "Gas mixture", "key_points": ["Gas moves through air."]},
            "scene_subject": "A glass of liquid gas on a table",
            "metaphor": {"name": "glass model", "visual_logic": "The glass represents the gas."},
        }
        analogy = copy.deepcopy(literal)
        analogy["narrative_purpose"] = "Use a glass as an analogy for the gas flow"
        self.assertTrue(_has_misleading_literal_metaphor(literal))
        self.assertFalse(_has_misleading_literal_metaphor(analogy))

    def test_visible_numbers_are_ascii(self) -> None:
        self.assertEqual(ascii_digits("लगभग १२ किलोमीटर"), "लगभग 12 किलोमीटर")


if __name__ == "__main__":
    unittest.main()
