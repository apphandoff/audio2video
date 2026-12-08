from __future__ import annotations

import tempfile
from pathlib import Path
import unittest

from backend.artifact_store import ArtifactStore
from backend.jobs import PipelineSupervisor
from backend.slide_transitions import TRANSITIONS, ffmpeg_transition_graph, resolve_transition


class SlideTransitionTests(unittest.TestCase):
    def test_education_is_locked_and_other_modules_accept_every_option(self) -> None:
        self.assertEqual(resolve_transition("education"), "dark_dip")
        self.assertEqual(resolve_transition("education", "dark_dip"), "dark_dip")
        with self.assertRaises(ValueError):
            resolve_transition("education", "dissolve")
        for item in TRANSITIONS:
            self.assertEqual(resolve_transition("any-new-module", item["id"]), item["id"])
        with self.assertRaises(ValueError):
            resolve_transition("any-new-module", "unknown")

    def test_graph_centers_transitions_without_changing_total_duration(self) -> None:
        slides = [
            {"start_seconds": 0, "end_seconds": 2},
            {"start_seconds": 2, "end_seconds": 5},
            {"start_seconds": 5, "end_seconds": 9},
        ]
        for item in TRANSITIONS:
            with self.subTest(style=item["id"]):
                durations, graph, pad = ffmpeg_transition_graph(slides, item["id"])
                self.assertAlmostEqual(sum(durations) - 2 * 0.5, 9.0)
                self.assertIn("offset=1.750000", graph)
                self.assertIn("offset=4.750000", graph)
                self.assertIn(f"transition={item['ffmpeg']}", graph)
                if item["id"] == "dark_dip":
                    self.assertIn("format=gbrp", graph)
                    self.assertIn("1-0.72*sin(PI*P)", graph)
                self.assertEqual(pad, "[x2]")

    def test_saved_session_choice_is_read_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root)
            store.create_session("ABCD1234")
            store.write_json("ABCD1234", "render-options.json", {
                "version": 1, "genre": "cinematic-storyboard", "transition": "focus_shift",
            })
            restarted = PipelineSupervisor.__new__(PipelineSupervisor)
            restarted.artifacts = ArtifactStore(root)
            self.assertEqual(restarted._render_transition({"id": "ABCD1234", "genre": "cinematic-storyboard"}), "focus_shift")
