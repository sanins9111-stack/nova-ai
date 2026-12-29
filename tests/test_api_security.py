from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import api


class LocalApiSecurityTests(unittest.TestCase):
    def setUp(self):
        self.previous_token = api.API_TOKEN
        api.API_TOKEN = "test-local-token"
        self.client = TestClient(api.app)

    def tearDown(self):
        api.API_TOKEN = self.previous_token

    def test_plugin_zip_upload_cors_preflight_allows_put(self):
        response = self.client.options(
            "/api/plugins/install",
            headers={
                "Origin": "http://tauri.localhost",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(response.status_code, 200)
        allowed_methods = response.headers.get("access-control-allow-methods", "")
        self.assertIn("PUT", allowed_methods)

    def test_api_rejects_missing_local_token(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 401)

    def test_api_accepts_valid_local_token(self):
        with patch.object(api.runtime["client"], "list_models", side_effect=AssertionError("health must not contact Ollama")):
            response = self.client.get(
                "/api/health",
                headers={"Authorization": "Bearer test-local-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "service": "nova-local-api", "ollama": "not_checked"})

    def test_orderly_shutdown_cancels_active_requests_and_unloads_runtime(self):
        request_id = "test-shutdown-request"
        cancel_event = __import__("threading").Event()
        with api.active_lock:
            api.active[request_id] = cancel_event
        try:
            with patch.object(api.runtime["tasks"], "shutdown") as tasks_shutdown, patch.object(
                api.runtime["models"], "shutdown"
            ) as models_shutdown:
                response = self.client.post(
                    "/api/shutdown",
                    headers={"Authorization": "Bearer test-local-token"},
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(cancel_event.is_set())
            tasks_shutdown.assert_called_once_with()
            models_shutdown.assert_called_once_with()
        finally:
            with api.active_lock:
                api.active.pop(request_id, None)

    def test_permission_requests_are_listed_only_with_local_token(self):
        without_token = self.client.get("/api/permissions/pending")
        self.assertEqual(without_token.status_code, 401)
        with_token = self.client.get(
            "/api/permissions/pending",
            headers={"Authorization": "Bearer test-local-token"},
        )
        self.assertEqual(with_token.status_code, 200)
        self.assertIn("pending", with_token.json())

    def test_permission_decision_rejects_unknown_request(self):
        response = self.client.post(
            "/api/permissions/not-a-real-request/decision",
            headers={"Authorization": "Bearer test-local-token"},
            json={"approved": True},
        )
        self.assertEqual(response.status_code, 404)

    def test_context_compaction_respects_message_count(self):
        items = [{"role": "user", "content": str(i)} for i in range(5)]
        self.assertEqual(len(api.compact_history(items, 2)), 2)

    def test_context_limit_errors_explain_how_to_recover(self):
        message = api.friendly_generation_error("model context length exceeded")
        self.assertIn("num_ctx", message)
        self.assertIn("گفتگوی تازه", message)

    def test_unrelated_errors_are_preserved(self):
        self.assertEqual(api.friendly_generation_error("connection refused"), "connection refused")

    def test_saved_generation_settings_load_into_live_manager(self):
        old_settings = dict(api.runtime["config"].settings.get("ollama_options", {}))
        old_manager = dict(api.runtime["models"].options)
        old_file = api.SETTINGS_FILE
        with tempfile.TemporaryDirectory() as directory:
            api.SETTINGS_FILE = Path(directory) / "settings.local.json"
            api.SETTINGS_FILE.write_text(json.dumps({"num_ctx": 6144, "num_predict": 1536}), encoding="utf-8")
            try:
                api._load_local_settings()
                self.assertEqual(api.runtime["models"].options["num_ctx"], 6144)
                self.assertEqual(api.runtime["models"].options["num_predict"], 1536)
            finally:
                api.SETTINGS_FILE = old_file
                api.runtime["config"].settings["ollama_options"] = old_settings
                api.runtime["models"].options = old_manager

    def test_manual_model_roles_accept_only_installed_tags_and_persist(self):
        previous_config_roles = dict(api.runtime["config"].model_roles)
        previous_manager_roles = dict(api.runtime["models"].model_roles)
        previous_file = api.SETTINGS_FILE
        with tempfile.TemporaryDirectory() as directory:
            api.SETTINGS_FILE = Path(directory) / "settings.local.json"
            try:
                with patch.object(api.runtime["client"], "list_models", return_value=["main-q4", "coder-q4"]):
                    result = api.patch_model_roles(api.ModelRolesPatch(planner="main-q4", executor="coder-q4"))
                    self.assertEqual(result["configured"], {"planner": "main-q4", "executor": "coder-q4"})
                    self.assertEqual(api.runtime["models"].model_roles, result["configured"])
                    saved = json.loads(api.SETTINGS_FILE.read_text(encoding="utf-8"))
                    self.assertEqual(saved["model_roles"], result["configured"])
                    with self.assertRaises(api.HTTPException) as raised:
                        api.patch_model_roles(api.ModelRolesPatch(executor="not-installed"))
                    self.assertEqual(raised.exception.status_code, 400)
            finally:
                api.SETTINGS_FILE = previous_file
                api.runtime["config"].model_roles.clear()
                api.runtime["config"].model_roles.update(previous_config_roles)
                api.runtime["models"].model_roles.clear()
                api.runtime["models"].model_roles.update(previous_manager_roles)

    def test_saved_model_role_overrides_load_into_config_and_manager(self):
        previous_config_roles = dict(api.runtime["config"].model_roles)
        previous_manager_roles = dict(api.runtime["models"].model_roles)
        previous_file = api.SETTINGS_FILE
        with tempfile.TemporaryDirectory() as directory:
            api.SETTINGS_FILE = Path(directory) / "settings.local.json"
            api.SETTINGS_FILE.write_text(
                json.dumps({"model_roles": {"planner": "saved-main", "executor": "saved-coder"}}),
                encoding="utf-8",
            )
            try:
                api._load_local_settings()
                self.assertEqual(api.runtime["config"].model_roles["planner"], "saved-main")
                self.assertEqual(api.runtime["models"].model_roles["executor"], "saved-coder")
            finally:
                api.SETTINGS_FILE = previous_file
                api.runtime["config"].model_roles.clear()
                api.runtime["config"].model_roles.update(previous_config_roles)
                api.runtime["models"].model_roles.clear()
                api.runtime["models"].model_roles.update(previous_manager_roles)

    def test_model_generation_settings_update_live_manager_and_persist(self):
        old_settings = dict(api.runtime["config"].settings.get("ollama_options", {}))
        old_manager = dict(api.runtime["models"].options)
        old_file = api.SETTINGS_FILE
        with tempfile.TemporaryDirectory() as directory:
            api.SETTINGS_FILE = Path(directory) / "settings.local.json"
            try:
                api.patch_settings(api.SettingsPatch(num_ctx=8192, num_predict=2048))
                self.assertEqual(api.runtime["models"].options["num_ctx"], 8192)
                self.assertEqual(api.runtime["models"].options["num_predict"], 2048)
                self.assertTrue(api.SETTINGS_FILE.is_file())
            finally:
                api.SETTINGS_FILE = old_file
                api.runtime["config"].settings["ollama_options"] = old_settings
                api.runtime["models"].options = old_manager


if __name__ == "__main__":
    unittest.main()
