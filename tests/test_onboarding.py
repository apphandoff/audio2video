from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi import HTTPException

from backend import app as app_module
from backend.onboarding import ensure_state, is_first_run_workspace, read_state, write_state


class FirstRunDetectionTests(unittest.TestCase):
    def test_empty_checkout_and_empty_output_are_first_run(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-new-") as name:
            root = Path(name)
            (root / "output").mkdir()
            self.assertTrue(is_first_run_workspace(root, root / "output"))

    def test_any_output_entry_suppresses_onboarding(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-output-") as name:
            root = Path(name)
            output = root / "output"
            (output / "unfinished-session").mkdir(parents=True)
            self.assertFalse(is_first_run_workspace(root, output))

    def test_prior_project_log_suppresses_onboarding(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-log-") as name:
            root = Path(name)
            (root / "backend").mkdir()
            (root / "backend" / "previous-run.log").write_text("history", encoding="utf-8")
            self.assertFalse(is_first_run_workspace(root, root / "output"))

    def test_app_generated_runtime_and_dependency_logs_do_not_suppress_first_run(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-runtime-") as name:
            root = Path(name)
            runtime_logs = root / ".audio2video" / "local-runtime" / "logs"
            runtime_logs.mkdir(parents=True)
            (runtime_logs / "supervisor.log").write_text("runtime", encoding="utf-8")
            dependency_logs = root / "dashboard" / "node_modules_old" / "logs"
            dependency_logs.mkdir(parents=True)
            (dependency_logs / "install.log").write_text("cache", encoding="utf-8")
            (root / "output").mkdir()
            self.assertTrue(is_first_run_workspace(root, root / "output"))

    def test_missing_auth_file_fails_check_without_attempting_provider_call(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-auth-") as name:
            root = Path(name)
            local_settings = replace(
                app_module.settings,
                project_root=root,
                output_dir=root / "output",
                openai_auth_file=root / ".codex" / "auth.json",
            )
            with (
                patch.object(app_module, "settings", local_settings),
                patch.object(app_module, "auth_status", side_effect=AssertionError("missing auth must not call provider")),
            ):
                result = app_module.check_onboarding_connection()
            self.assertEqual(result["status"], "attention")
            self.assertFalse(result["authFileExists"])
            self.assertFalse(result["modelReady"])
            self.assertFalse(result["allRequiredPassed"])
            self.assertEqual(
                [row["id"] for row in result["checks"]],
                ["account", "planner", "images", "transcription", "rendering"],
            )


class PersistentOnboardingTests(unittest.TestCase):
    def test_onboarding_api_initializes_only_for_empty_output_without_project_logs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-api-new-") as name:
            root = Path(name)
            output = root / "output"
            output.mkdir()
            local_settings = replace(
                app_module.settings,
                project_root=root,
                output_dir=output,
                state_dir=root / ".audio2video",
                openai_auth_file=root / ".codex" / "auth.json",
            )
            with patch.object(app_module, "settings", local_settings), patch.object(
                app_module, "_safe_auth_status", return_value={"authenticated": False, "status": "missing_auth_file"}
            ):
                result = app_module.get_onboarding()
            self.assertTrue(result["required"])
            self.assertTrue((local_settings.state_dir / "onboarding.json").is_file())

    def test_onboarding_api_skips_existing_output_and_prior_project_logs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-api-used-") as name:
            root = Path(name)
            output = root / "output"
            (output / "old-session").mkdir(parents=True)
            (root / "previous.log").write_text("history", encoding="utf-8")
            state_dir = root / ".audio2video"
            local_settings = replace(
                app_module.settings,
                project_root=root,
                output_dir=output,
                state_dir=state_dir,
                openai_auth_file=root / ".codex" / "auth.json",
            )
            with patch.object(app_module, "settings", local_settings), patch.object(
                app_module, "_safe_auth_status", return_value={"authenticated": False, "status": "missing_auth_file"}
            ):
                result = app_module.get_onboarding()
            self.assertFalse(result["required"])
            self.assertFalse((state_dir / "onboarding.json").exists())

    def test_first_run_gate_survives_output_creation_until_explicit_completion(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-state-") as name:
            root = Path(name)
            marker = root / ".audio2video" / "onboarding.json"
            initial = ensure_state(marker, first_run=True)
            (root / "output").mkdir()
            (root / "output" / "partial-session").mkdir()

            reopened = ensure_state(marker, first_run=False)
            self.assertTrue(initial["required"])
            self.assertTrue(reopened["required"])

            reopened.update({"required": False, "completed": True})
            write_state(marker, reopened)
            completed = ensure_state(marker, first_run=False)
            self.assertFalse(completed["required"])
            self.assertTrue(completed["completed"])

    def test_existing_workspace_with_output_skips_first_run_setup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-existing-") as name:
            root = Path(name)
            output = root / "output"
            output.mkdir()
            (output / "old-session").mkdir()
            marker = root / ".audio2video" / "onboarding.json"
            result = ensure_state(marker, first_run=is_first_run_workspace(root, output))
            self.assertFalse(result["required"])
            self.assertFalse(marker.exists())

    def test_corrupt_marker_does_not_claim_completion(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-corrupt-") as name:
            marker = Path(name) / "onboarding.json"
            marker.write_text("not-json", encoding="utf-8")
            state = ensure_state(marker, first_run=True)
            self.assertTrue(state["required"])
            self.assertFalse(state["completed"])
            self.assertTrue(read_state(marker)["required"])

    def test_completion_requires_a_fresh_successful_check_token(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-onboarding-complete-") as name:
            root = Path(name)
            auth_file = root / "auth.json"
            auth_file.write_text("{}", encoding="utf-8")
            state_dir = root / ".audio2video"
            marker = state_dir / "onboarding.json"
            write_state(marker, {
                "version": 1, "required": True, "completed": False,
                "lastCheck": {
                    "id": "a-valid-server-check-token-1234",
                    "checkedAt": app_module.time.time(),
                    "allRequiredPassed": True,
                    "authenticated": True,
                },
            })
            local_settings = replace(app_module.settings, state_dir=state_dir, openai_auth_file=auth_file)
            with patch.object(app_module, "settings", local_settings), patch.object(
                app_module, "_safe_auth_status", return_value={"authenticated": True}
            ):
                with self.assertRaises(HTTPException) as rejected:
                    app_module.complete_onboarding("not-the-check-token-123456")
                self.assertEqual(rejected.exception.status_code, 409)
                completed = app_module.complete_onboarding("a-valid-server-check-token-1234")
            self.assertTrue(completed["completed"])
            self.assertFalse(read_state(marker)["required"])


if __name__ == "__main__":
    unittest.main()
