from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.artifact_store import ArtifactStore
from backend.audio_store import AudioStore
from backend.config import Settings
from backend.events import EventRecorder
from backend.groq_transcription import GroqProvider, GroqProviderError
from backend.jobs import PipelineSupervisor
from backend.transcription_service import CHUNK_SECONDS, transcribe_session


class TranscriptionScratchCleanupRegression(unittest.TestCase):
    def test_chunk_timing_failure_does_not_disable_credentials(self) -> None:
        from backend.transcription_service import _disables_provider

        for code in ("invalid_timestamps", "invalid_transcript", "local_transcription_failed", "provider_unavailable", "file_too_large", "rate_limited"):
            self.assertFalse(_disables_provider(code), code)
        for code in ("auth_error", "forbidden", "model_unavailable", "local_model_unavailable"):
            self.assertTrue(_disables_provider(code), code)

    def setUp(self) -> None:
        # These containment tests use non-audio fixtures and simulated providers.
        # Real measured-boundary/provider evidence is checked separately.
        from backend import transcription_service
        boundary_probe = patch(
            "backend.transcription_service._speech_context_starts",
            side_effect=lambda source, duration: [
                i * transcription_service.CHUNK_SECONDS
                for i in range(__import__("math").ceil(duration / transcription_service.CHUNK_SECONDS))
            ],
        )
        boundary_probe.start()
        self.addCleanup(boundary_probe.stop)

    def test_decoder_chunks_are_bounded_and_do_not_inject_instruction_text(self) -> None:
        from backend.groq_transcription import language_request

        self.assertEqual(CHUNK_SECONDS, 5.0)
        from backend.transcription_service import CHUNK_OVERLAP_SECONDS
        self.assertEqual(CHUNK_OVERLAP_SECONDS, 10.0)
        self.assertEqual(language_request("hindi"), ("hi", ""))
        self.assertEqual(language_request("english"), ("en", ""))

    def test_resume_uses_committed_time_not_obsolete_chunk_count(self) -> None:
        from backend.transcription_service import _read_live_state

        with tempfile.TemporaryDirectory(prefix="a2v-chunk-migration-") as name:
            artifacts = ArtifactStore(Path(name))
            artifacts.create_session("ABCD1234")
            artifacts.write_json("ABCD1234", "transcript.live.json", {
                "completed_chunks": 4,
                "committed_until_seconds": 480.0,
                "completed_until_seconds": 506.02,
                "segments": [
                    {"start": 478.87, "end": 479.93, "text": "दूसरा round होगा"},
                    {"start": 480.0, "end": 506.02, "text": ". " * 100},
                ],
            })
            segments, _, count, _ = _read_live_state(artifacts, "ABCD1234", 1184.519546)
        self.assertEqual(count, 96)
        self.assertEqual([segment["text"] for segment in segments], ["दूसरा round होगा"])

    def test_overlong_groq_word_timestamp_rejects_provider_chunk_and_uses_next_provider(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-word-timing-fallback-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            session_id = "JKLM1234"
            artifacts.create_session(session_id)
            providers = [
                GroqProvider("groq-1", "Groq 1", "GROQ_API_KEY1", "test-key-1", "whisper-large-v3"),
                GroqProvider("groq-2", "Groq 2", "GROQ_API_KEY2", "test-key-2", "whisper-large-v3"),
            ]
            source_bytes = b"test source"
            source_hash = hashlib.sha256(source_bytes).hexdigest()
            store.create_session(
                session_id=session_id,
                source_filename="input.m4a",
                source_path="input.m4a",
                source_sha256=source_hash,
                custom_prompt="",
                model="gpt-6-luna",
                reasoning_effort="medium",
                transcription_language="hindi",
                transcription_provider_order=[provider.id for provider in providers],
            )
            source = artifacts.session_dir(session_id) / "input.m4a"
            source.write_bytes(source_bytes)

            preceding = [
                {"start": float(i * 2), "end": float(i * 2 + 1), "text": f"word-{i}", "words": [
                    {"word": f"word-{i}", "start": float(i * 2), "end": float(i * 2 + 0.2)},
                ]}
                for i in range(5)
            ]
            malformed = preceding + [{
                "start": 44.16,
                "end": 72.58,
                "text": "transcript segment ending in hai",
                "words": [{"word": "है।", "start": 55.44, "end": 72.58}],
            }]
            corrected = preceding + [{
                "start": 44.16,
                "end": 72.58,
                "text": "transcript segment ending in hai",
                "words": [{"word": "है।", "start": 55.44, "end": 55.58}],
            }]
            provider_calls: list[str] = []

            def fake_transcribe(provider, *_args, **_kwargs):
                provider_calls.append(provider.id)
                if len(provider_calls) == 1:
                    return {"text": "bad alignment", "segments": malformed, "limits": {}}
                if len(provider_calls) == 2:
                    return {"text": "corrected alignment", "segments": corrected, "limits": {}}
                return {"text": "", "segments": [], "limits": {}}

            with patch("backend.transcription_service.CHUNK_SECONDS", 120.0), patch(
                "backend.transcription_service.configured_groq_providers",
                return_value=providers,
            ), patch("backend.transcription_service._write_chunk"), patch(
                "backend.transcription_service.transcribe_file", side_effect=fake_transcribe,
            ):
                result = transcribe_session(
                    session_id=session_id,
                    audio_path=source,
                    duration_seconds=121.0,
                    attempt=1,
                    settings=settings,
                    store=store,
                    artifacts=artifacts,
                    emit=lambda *_args, **_kwargs: None,
                    language="hindi",
                    provider_order=[provider.id for provider in providers],
                    maximum_word_seconds=10.0,
                )

            attempts = store.get_session(session_id).get("transcription_provider_attempts") or []
            completed = store.get_transcription(session_id) or {}

        self.assertEqual(provider_calls, ["groq-1", "groq-2", "groq-1"])
        self.assertEqual(result.segment_count, 6)
        self.assertEqual(completed["provider"], "groq-1")
        last_word = result.transcript["segments"][5]["words"][-1]
        self.assertEqual(last_word["start"], 55.44)
        self.assertEqual(last_word["end"], 55.58)
        invalid_attempts = [item for item in attempts if item.get("code") == "invalid_timestamps"]
        self.assertEqual([item["provider"] for item in invalid_attempts], ["groq-1"])

    def test_winerror_1450_removing_empty_asr_root_does_not_replace_stage_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-winerror-1450-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            session_id = "ABCD1234"
            artifacts.create_session(session_id)
            providers = [
                GroqProvider("groq-3", "Groq 3", "GROQ_API_KEY3", "test-key-3", "whisper-large-v3"),
                GroqProvider("groq-2", "Groq 2", "GROQ_API_KEY2", "test-key-2", "whisper-large-v3"),
                GroqProvider("groq-1", "Groq 1", "GROQ_API_KEY1", "test-key-1", "whisper-large-v3"),
            ]
            source_bytes = b"test source"
            source_hash = hashlib.sha256(source_bytes).hexdigest()
            store.create_session(
                session_id=session_id,
                source_filename="input.m4a",
                source_path="input.m4a",
                source_sha256=source_hash,
                custom_prompt="",
                model="gpt-6-luna",
                reasoning_effort="medium",
                transcription_language="hindi",
                transcription_provider_order=[item.id for item in providers],
            )
            source = artifacts.session_dir(session_id) / "input.m4a"
            source.write_bytes(source_bytes)

            class PlanningStub:
                def attach_image_service(self, _image_service) -> None:
                    return None

            supervisor = PipelineSupervisor(
                settings=settings,
                store=store,
                artifacts=artifacts,
                events=EventRecorder(store, artifacts),
                image_service=object(),
                planning_service=PlanningStub(),
            )

            provider_calls: list[str] = []

            def fake_transcribe(provider, *_args, **_kwargs):
                provider_calls.append(provider.id)
                if len(provider_calls) == 1:
                    return {
                        "text": "पहला खंड",
                        "segments": [{"start": 0, "end": 1, "text": "पहला खंड"}],
                        "limits": {},
                    }
                raise GroqProviderError(
                    "The provider echoed its guidance prompt.",
                    code="invalid_transcript",
                    provider_id=provider.id,
                )

            real_rmdir = os.rmdir
            scratch_roots: list[Path] = []

            def fail_asr_root_removal(path, *args, **kwargs):
                candidate = Path(os.fspath(path))
                if candidate.name.startswith("audio2video-asr-"):
                    scratch_roots.append(candidate)
                    raise OSError(
                        None,
                        "Insufficient system resources exist to complete the requested service",
                        str(candidate),
                        1450,
                    )
                return real_rmdir(path, *args, **kwargs)

            try:
                with patch(
                    "backend.transcription_service.configured_groq_providers",
                    return_value=providers,
                ), patch("backend.transcription_service._write_chunk"), patch(
                    "backend.transcription_service.transcribe_file",
                    side_effect=fake_transcribe,
                ), patch("os.rmdir", side_effect=fail_asr_root_removal):
                    with self.assertLogs("backend.transcription_service", level="WARNING") as captured:
                        with patch.object(
                            supervisor,
                            "_ensure_probe",
                            return_value={"duration_seconds": CHUNK_SECONDS * 5 + 35.7},
                        ):
                            supervisor._run_session(session_id, threading.Event())
            finally:
                supervisor.stop()
                for scratch_root in scratch_roots:
                    if scratch_root.is_dir() and not any(scratch_root.iterdir()):
                        real_rmdir(str(scratch_root))

            failed_session = store.get_session(session_id)
            failed_event = next(
                item for item in reversed(store.events_after(session_id, 0, 100))
                if item["kind"] == "failed"
            )

        self.assertEqual(provider_calls, ["groq-3", "groq-3", "groq-2", "groq-1"])
        self.assertEqual(failed_session["error_code"], "transcription_failed")
        self.assertIn("echoed", failed_session["error_message"].casefold())
        self.assertNotIn("1450", failed_session["error_message"])
        self.assertTrue(any("winerror=1450" in message for message in captured.output))
        self.assertIn("echoed", failed_event["payload"]["error_message"].casefold())
        self.assertNotIn("1450", failed_event["payload"]["error_message"])

    def test_winerror_1450_removing_empty_asr_root_after_success_is_nonfatal(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-winerror-1450-success-") as name:
            root = Path(name)
            settings = Settings.from_environment(root)
            store = AudioStore(root / "state.sqlite3")
            artifacts = ArtifactStore(root / "output")
            session_id = "EFGH5678"
            artifacts.create_session(session_id)
            providers = [
                GroqProvider("groq-1", "Groq 1", "GROQ_API_KEY1", "test-key-1", "whisper-large-v3"),
            ]
            store.create_session(
                session_id=session_id,
                source_filename="input.m4a",
                source_path="input.m4a",
                source_sha256="b" * 64,
                custom_prompt="",
                model="gpt-6-luna",
                reasoning_effort="medium",
                transcription_language="hindi",
                transcription_provider_order=[item.id for item in providers],
            )
            source = root / "input.m4a"
            source.write_bytes(b"test source")
            real_rmdir = os.rmdir
            scratch_roots: list[Path] = []

            def fail_asr_root_removal(path, *args, **kwargs):
                candidate = Path(os.fspath(path))
                if candidate.name.startswith("audio2video-asr-"):
                    scratch_roots.append(candidate)
                    raise OSError(
                        None,
                        "Insufficient system resources exist to complete the requested service",
                        str(candidate),
                        1450,
                    )
                return real_rmdir(path, *args, **kwargs)

            try:
                with patch(
                    "backend.transcription_service.configured_groq_providers",
                    return_value=providers,
                ), patch("backend.transcription_service._write_chunk"), patch(
                    "backend.transcription_service.transcribe_file",
                    return_value={
                        "text": "सफल खंड",
                        "segments": [{"start": 0, "end": 1, "text": "सफल खंड"}],
                        "limits": {},
                    },
                ), patch("os.rmdir", side_effect=fail_asr_root_removal):
                    with self.assertLogs("backend.transcription_service", level="WARNING") as captured:
                        completed = transcribe_session(
                            session_id=session_id,
                            audio_path=source,
                            duration_seconds=1.0,
                            attempt=1,
                            settings=settings,
                            store=store,
                            artifacts=artifacts,
                            emit=lambda *_args, **_kwargs: None,
                            language="hindi",
                            provider_order=[item.id for item in providers],
                        )
                    transcription_status = store.get_transcription(session_id)["status"]
            finally:
                for scratch_root in scratch_roots:
                    if scratch_root.is_dir() and not any(scratch_root.iterdir()):
                        real_rmdir(str(scratch_root))

        self.assertEqual(completed.segment_count, 1)
        self.assertEqual(transcription_status, "complete")
        self.assertTrue(any("winerror=1450" in message for message in captured.output))


if __name__ == "__main__":
    unittest.main()
