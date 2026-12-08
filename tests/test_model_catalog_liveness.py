from __future__ import annotations

import time
import unittest
from threading import Event
from unittest.mock import patch

from backend import app as app_module


class ModelCatalogLivenessTests(unittest.TestCase):
    def test_watchdog_liveness_is_independent_of_provider_and_auth_status(self) -> None:
        with (
            patch.object(app_module, "_safe_auth_status", side_effect=AssertionError("auth checked by liveness")),
            patch.object(app_module, "_cached_model_catalog", side_effect=AssertionError("model catalog checked by liveness")),
        ):
            self.assertEqual(app_module.live(), {"ok": True, "service": "audio2video"})

    def test_health_uses_cached_snapshot_without_calling_provider_discovery(self) -> None:
        auth = {
            "authenticated": True,
            "credentialFingerprint": "test-fingerprint",
            "status": "authenticated",
        }
        catalog = {
            "status": "ready",
            "message": None,
            "models": [{"id": app_module.settings.openai_model, "reasoningEfforts": ["low"]}],
            "imageGenerationAvailable": True,
        }
        expired_cache = (time.monotonic() - 90.0, "test-fingerprint", catalog)

        with (
            patch.object(app_module, "_safe_auth_status", return_value=auth),
            patch.object(app_module, "_model_catalog_cache", expired_cache),
            patch.object(app_module, "_cached_model_catalog", side_effect=AssertionError("provider discovery called by liveness")),
            patch.object(app_module, "_transcription_provider_rows", return_value=[]),
        ):
            health = app_module.health()

        self.assertTrue(health["ok"])
        self.assertTrue(health["modelAvailable"])
        self.assertEqual(health["modelCatalogStatus"], "ready")

    def test_expired_catalog_is_served_while_refresh_runs_off_request(self) -> None:
        auth = {
            "authenticated": True,
            "credentialFingerprint": "test-fingerprint",
            "status": "authenticated",
        }
        stale = {
            "status": "ready",
            "message": None,
            "models": [{"id": "old-model", "supportsImageGeneration": False}],
            "imageGenerationAvailable": False,
        }
        fresh = [{"id": "new-model", "supportsImageGeneration": True}]
        refresh_started = Event()
        release_refresh = Event()
        expired_cache = (time.monotonic() - 90.0, "test-fingerprint", stale)

        def slow_catalog(**_kwargs: object) -> list[dict[str, object]]:
            refresh_started.set()
            release_refresh.wait(3.0)
            return fresh

        with (
            patch.object(app_module, "auth_status", return_value=auth),
            patch.object(app_module, "openaimodels", side_effect=slow_catalog),
            patch.object(app_module, "_model_catalog_cache", expired_cache),
            patch.object(app_module, "_model_catalog_refreshing", False),
        ):
            try:
                result = app_module._cached_model_catalog()
                self.assertEqual(result, stale)
                self.assertTrue(refresh_started.wait(1.0))
                release_refresh.set()
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline:
                    if app_module._model_catalog_cache[2]["models"] == fresh:
                        break
                    time.sleep(0.01)
                self.assertEqual(app_module._model_catalog_cache[2]["models"], fresh)
            finally:
                release_refresh.set()


if __name__ == "__main__":
    unittest.main()
