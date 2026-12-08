"""FOZE8868's punctuation-only Groq tail must not become a visual beat."""

import unittest

from backend.schemas import (
    _canonicalize_outline_section_nodes, _pacing_window_issues,
    _source_text_map, _transcript_segment_ids_for_window,
    validate_outline_preflight, OutlineValidationError,
)
from backend.transcription_service import _normalise_live_segment


class NonSpeechTranscriptTests(unittest.TestCase):
    duration = 10.266063
    segments = [
        {"id": 0, "start_seconds": 0.0, "end_seconds": 4.4,
         "text": "If your brain just recognized itself in this, tell me in the comments."},
        {"id": 1, "start_seconds": 5.0, "end_seconds": 7.6,
         "text": "I'm human apparently, I won't judge."},
        {"id": 2, "start_seconds": 7.6, "end_seconds": 10.0,
         "text": "Subscribe! We're only getting started!"},
        {"id": 3, "start_seconds": 10.0, "end_seconds": 10.26, "text": "."},
    ]

    def test_preflight_accepts_one_frame_section_with_a_proven_silent_tail(self):
        preflight = {"version": 1, "title": "Invitation", "transcript_language": "english",
                     "sections": [
                         {"number": 1, "title": "Recognition", "start_seconds": 0.0,
                          "end_seconds": 5.0, "planned_nodes": ["Recognize yourself"]},
                         {"number": 2, "title": "Invitation", "start_seconds": 5.0,
                          "end_seconds": self.duration, "planned_nodes": ["Join the conversation"]},
                     ]}
        result = validate_outline_preflight(preflight, duration_seconds=self.duration,
                    expected_language="english", genre="stick-figure", transcript_segments=self.segments)
        self.assertEqual([len(section["planned_nodes"]) for section in result["sections"]], [1, 1])
        spoken_tail = [*self.segments[:-1], {**self.segments[-1], "text": "Goodbye!"}]
        with self.assertRaises(OutlineValidationError):
            validate_outline_preflight(preflight, duration_seconds=self.duration,
                expected_language="english", genre="stick-figure", transcript_segments=spoken_tail)

    def test_exact_foze_tail_does_not_fail_five_second_spoken_span(self):
        for genre in ("stick-figure", "cinematic-storyboard"):
            with self.subTest(genre=genre):
                issues = _pacing_window_issues(
                    [{"outline_node_id": "1.1", "start_seconds": 0.0, "end_seconds": 5.0},
                     {"outline_node_id": "2.1", "start_seconds": 5.0, "end_seconds": self.duration}],
                    duration_seconds=self.duration, genre=genre, enforce_pacing=True,
                    transcript_segments=self.segments,
                )
                self.assertEqual(issues, [])
        spoken_tail = [*self.segments[:-1], {**self.segments[-1], "text": "Goodbye!"}]
        self.assertTrue(_pacing_window_issues(
            [{"outline_node_id": "2.1", "start_seconds": 5.0, "end_seconds": self.duration}],
            duration_seconds=self.duration, genre="stick-figure", enforce_pacing=True,
            transcript_segments=spoken_tail,
        ), "An actual spoken overlong frame must still be rejected")

    def test_source_bindings_and_outline_do_not_invent_a_punctuation_claim(self):
        self.assertEqual(_transcript_segment_ids_for_window(
            start=5.0, end=self.duration, transcript_segments=self.segments,
        ), [1, 2])
        self.assertNotIn(3, _source_text_map(self.segments))
        nodes, removed, _ = _canonicalize_outline_section_nodes(
            [{"id": "2.1", "start_seconds": 5.0, "end_seconds": 10.0},
             {"id": "2.2", "start_seconds": 10.0, "end_seconds": self.duration}],
            section_number=2, section_start=5.0, section_end=self.duration,
            duration_seconds=self.duration, transcript_segments=self.segments,
        )
        self.assertEqual(len(nodes), 1)
        self.assertEqual(removed, 1)

    def test_live_groq_ingest_filters_non_words_in_both_languages(self):
        for text in (".", "...", "।", "!?", " ", "—", "🎵"):
            with self.subTest(text=text):
                self.assertIsNone(_normalise_live_segment(
                    {"start": 10.0, "end": 10.26, "text": text}, self.duration, 3,
                ))
        for text in ("Subscribe!", "हाँ।", "42"):
            self.assertEqual(_normalise_live_segment(
                {"start": 10.0, "end": 10.26, "text": text}, self.duration, 3,
            )["text"], text)


if __name__ == "__main__":
    unittest.main()
