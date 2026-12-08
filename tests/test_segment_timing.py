"""Timing-contract regressions; these are unit checks, not provider proof."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from backend.artifact_store import ArtifactStore
from backend.planning_service import _timing_prompt_contract
from backend.schemas import canonical_transcript, _transcript_window_issues
from backend.transcription_service import _normalise_live_segment, _read_live_state, transcribe_session


class SegmentTimingTest(unittest.TestCase):
    def test_completed_checkpoint_restores_actual_groq_provider_metadata(self):
        from backend.groq_transcription import GroqProvider
        with tempfile.TemporaryDirectory() as name:
            artifacts = ArtifactStore(Path(name))
            artifacts.create_session("ABCD1234")
            artifacts.write_json("ABCD1234", "transcript.live.json", {
                "version": 1, "attempt": 1, "source_sha256": "a" * 64,
                "timing_granularity": "segment", "completed_chunks": 1,
                "committed_until_seconds": 4.5, "completed_until_seconds": 4.5,
                "segments": [{"id": 0, "start_seconds": 0, "end_seconds": 4.5,
                              "text": "Completed source narration", "timing_granularity": "segment",
                              "timing_provenance": {"provider": "groq-2", "model": "whisper-large-v3-turbo",
                                                    "request_id": "original-groq-request",
                                                    "source_start_seconds": 0, "source_end_seconds": 4.5,
                                                    "provider_start_seconds": 0, "provider_end_seconds": 4.5}}],
            })
            provider = GroqProvider("groq-1", "Groq 1", "KEY", "unused", "different-current-model", "https://example.invalid")
            store = MagicMock()
            store.get_session.return_value = {"attempt": 2, "source_sha256": "a" * 64}
            settings = MagicMock(whisper_model="wrong-local-model")
            with patch("backend.transcription_service._provider_sequence", return_value=[provider]), \
                 patch("backend.transcription_service.transcribe_file") as provider_call, \
                 patch("backend.transcription_service._write_chunk") as chunk_write:
                result = transcribe_session(session_id="ABCD1234", audio_path=Path(name) / "input.m4a",
                                            duration_seconds=4.5, attempt=2, settings=settings,
                                            store=store, artifacts=artifacts, emit=MagicMock(), language="english")
            provider_call.assert_not_called()
            chunk_write.assert_not_called()
            self.assertEqual((result.provider, result.model, result.device),
                             ("groq-2", "whisper-large-v3-turbo", "groq"))
            self.assertEqual(store.upsert_transcription.call_args.kwargs["provider"], "groq-2")
            self.assertEqual(store.update_transcription_selection.call_args.kwargs["provider_used"], "groq-2")
            self.assertEqual(result.transcript["segments"][0]["timing_provenance"]["request_id"],
                             "original-groq-request")

    def test_completed_short_final_clip_is_not_discarded_on_resume(self):
        with tempfile.TemporaryDirectory() as name:
            artifacts = ArtifactStore(Path(name))
            artifacts.create_session("ABCD1234")
            artifacts.write_json("ABCD1234", "transcript.live.json", {
                "version": 1, "timing_granularity": "segment", "completed_chunks": 237,
                "committed_until_seconds": 1184.519546,
                "completed_until_seconds": 1184.519546,
                "segments": [{"id": 0, "start": 1180, "end": 1184.22,
                              "text": "final spoken words", "timing_granularity": "segment"}],
            })
            rows, _, count, _ = _read_live_state(artifacts, "ABCD1234", 1184.519546)
            self.assertEqual(count, 237)
            self.assertEqual(rows[-1]["end_seconds"], 1184.22)

    def test_api_keys_share_request_budget_instead_of_bypassing_org_limit(self):
        from backend.groq_transcription import GroqProvider, _reserve_transcription_slot, _next_transcription_request
        one = GroqProvider("one", "One", "ONE", "unused", "budget-test-model", "https://example.invalid")
        two = GroqProvider("two", "Two", "TWO", "unused", "budget-test-model", "https://example.invalid")
        waits = []
        class Cancellation:
            def wait(self, delay):
                waits.append(delay)
                return False
        scope = one.base_url + ":" + one.model
        _next_transcription_request.pop(scope, None)
        with patch.dict("os.environ", {"GROQ_TRANSCRIPTION_REQUESTS_PER_MINUTE": "20"}), patch("backend.groq_transcription.time.monotonic", return_value=100):
            _reserve_transcription_slot(one, Cancellation())
            _reserve_transcription_slot(two, Cancellation())
        self.assertEqual(waits, [0, 3])
        _next_transcription_request.pop(scope, None)

    def test_new_attempt_reuses_verified_committed_segment_checkpoint(self):
        with tempfile.TemporaryDirectory() as name:
            artifacts = ArtifactStore(Path(name))
            artifacts.create_session("ABCD1234")
            artifacts.write_json("ABCD1234", "transcript.live.json", {
                "version": 1, "attempt": 1, "source_sha256": "a" * 64,
                "timing_granularity": "segment", "completed_chunks": 60,
                "committed_until_seconds": 300, "completed_until_seconds": 300,
                "segments": [{"id": 0, "start": 295, "end": 300,
                              "text": "committed source", "timing_granularity": "segment"}],
            })
            rows, _, count, _ = _read_live_state(
                artifacts, "ABCD1234", 1184.519546, expected_attempt=2,
                expected_source_sha256="a" * 64, expected_timing_granularity="segment",
            )
            self.assertEqual(count, 60)
            self.assertEqual(rows[0]["end_seconds"], 300)
            self.assertEqual(_read_live_state(
                artifacts, "ABCD1234", 1184.519546, expected_attempt=2,
                expected_source_sha256="b" * 64, expected_timing_granularity="segment",
            ), ([], 0, 0, []))

    def test_provider_segment_cannot_be_split_into_fictional_word_windows(self):
        # Exact interval returned for the second RRIH6853 failing-region probe.
        segments = [{"id": 0, "start_seconds": 0.0, "end_seconds": 30.0,
                     "words": [], "timing_granularity": "segment"}]
        issues = _transcript_window_issues(
            [{"id": "1.1", "start_seconds": 0.0, "end_seconds": 5.0,
              "source_segment_ids": [0]}],
            transcript_segments=segments, duration_seconds=30.84,
        )
        self.assertEqual(len(issues), 1)
        self.assertIn("provider-timed segment", issues[0].rule)
        self.assertEqual(issues[0].offending_text["boundary_seconds"], 5.0)

    def test_real_segment_endpoints_are_accepted(self):
        segments = [{"id": 0, "start_seconds": 0, "end_seconds": 5,
                     "words": [], "timing_granularity": "segment"},
                    {"id": 1, "start_seconds": 5, "end_seconds": 10,
                     "words": [], "timing_granularity": "segment"}]
        self.assertEqual(_transcript_window_issues(
            [{"id": "1.1", "start_seconds": 0, "end_seconds": 5,
              "source_segment_ids": [0]},
             {"id": "1.2", "start_seconds": 5, "end_seconds": 10,
              "source_segment_ids": [1]}],
            transcript_segments=segments, duration_seconds=10,
        ), [])

    def test_normalization_and_canonicalization_keep_provider_provenance(self):
        raw = {"start": 0.0, "end": 5.0, "text": "source narration",
               "timing_granularity": "segment",
               "timing_provenance": {"request_id": "recorded-request",
                                     "source_start_seconds": 195.0}}
        row = _normalise_live_segment(raw, 210.0, 0, offset_seconds=195.0)
        transcript = canonical_transcript(
            {"version": 1, "language": "hi", "timing_granularity": "segment",
             "segments": [row]}, duration_seconds=210.0,
        )
        self.assertEqual(transcript["timing_granularity"], "segment")
        self.assertEqual(transcript["segments"][0]["timing_provenance"], raw["timing_provenance"])
        self.assertEqual(transcript["segments"][0]["words"], [])

    def test_old_word_checkpoint_is_not_mixed_with_new_segment_timing(self):
        with tempfile.TemporaryDirectory() as name:
            artifacts = ArtifactStore(Path(name))
            artifacts.create_session("ABCD1234")
            artifacts.write_json("ABCD1234", "transcript.live.json", {
                "version": 1, "completed_chunks": 1, "committed_until_seconds": 30,
                "segments": [{"start": 0, "end": 30, "text": "legacy"}],
            })
            self.assertEqual(_read_live_state(
                artifacts, "ABCD1234", 60,
                expected_timing_granularity="segment",
            ), ([], 0.0, 0, []))

    def test_planner_does_not_request_nonexistent_word_timing(self):
        prompt = _timing_prompt_contract(
            "Use transcript word boundaries; HOST-SOLVED WORD-BOUNDARY WINDOWS.",
            {"timing_granularity": "segment"},
        )
        self.assertIn("provider segment boundaries", prompt)
        self.assertIn("SEGMENT-BOUNDARY WINDOWS", prompt)
        self.assertIn("No word timestamps exist", prompt)


if __name__ == "__main__":
    unittest.main()
