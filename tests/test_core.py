from __future__ import annotations
import os
import tempfile
import zipfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from core.config import load_config
from core.exceptions import PermissionDenied, ModelError
from core.model_manager import ModelManager
from core.permission_manager import PermissionManager
from core.planner import Planner
from core.plugin_manager import PluginManager
from core.event_bus import EventBus
from core.tool_registry import ToolRegistry
from interfaces.plugin_interface import ToolDefinition


class ConfigTests(unittest.TestCase):
    def test_project_configuration_loads(self):
        root = Path(__file__).resolve().parents[1]
        config = load_config(root)
        self.assertIn("planner", config.model_roles)
        self.assertIn("executor", config.model_roles)
        self.assertEqual(config.ollama_base_url, "http://127.0.0.1:11434")


class PermissionTests(unittest.TestCase):
    def test_capability_is_denied_by_default(self):
        manager = PermissionManager({"capabilities": {}})
        with self.assertRaises(PermissionDenied):
            manager.authorize("test.tool", ("filesystem.read",))

    def test_sensitive_capability_requires_user_confirmation(self):
        policy = {"capabilities": {"filesystem.read": {"allowed": True, "require_confirmation": True}}}
        denied = PermissionManager(policy, confirmation_handler=lambda *_: False)
        with self.assertRaises(PermissionDenied):
            denied.authorize("test.tool", ("filesystem.read",))
        allowed = PermissionManager(policy, confirmation_handler=lambda *_: True)
        allowed.authorize("test.tool", ("filesystem.read",))

    def test_tool_input_and_output_contracts_are_checked(self):
        from core.exceptions import ToolError
        policy = PermissionManager({"capabilities": {}})
        registry = ToolRegistry(policy)
        definition = ToolDefinition(
            id="demo.contract", plugin_id="demo", description="schema test",
            handler=lambda data, _ctx: {"ok": "not-a-boolean"},
            input_schema={
                "type": "object", "required": ["message"], "additionalProperties": False,
                "properties": {"message": {"type": "string", "minLength": 1}},
            },
            output_schema={"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
        )
        registry.register(definition)
        with self.assertRaises(ToolError):
            registry.execute("demo.contract", {"other": "value"})
        with self.assertRaises(ToolError):
            registry.execute("demo.contract", {"message": "valid input"})

    def test_tool_must_not_escalate_manifest_permissions(self):
        permission_manager = PermissionManager({"capabilities": {}})
        registry = ToolRegistry(permission_manager)
        definition = ToolDefinition(
            id="demo.bad", plugin_id="demo", description="test", handler=lambda _data, _ctx: None,
            permissions=("filesystem.write",),
        )
        from core.exceptions import PluginError
        with self.assertRaises(PluginError):
            registry.register(definition, declared_permissions={"filesystem.read"})


class ModelManagerTests(unittest.TestCase):
    def test_switch_unloads_previous_model_before_call(self):
        client = Mock()
        client.chat.side_effect = ["planner", "executor"]
        manager = ModelManager(
            client,
            {"planner": "planner-local", "executor": "coder-local"},
            keep_alive="1m",
        )
        messages = [{"role": "user", "content": "test"}]
        self.assertEqual(manager.chat("planner", messages), "planner")
        self.assertEqual(manager.chat("executor", messages), "executor")
        client.unload_model.assert_called_once_with("planner-local")
        self.assertEqual(manager.active_model, "coder-local")

    def test_explicit_load_and_unload(self):
        client = Mock()
        manager = ModelManager(client, {"planner": "planner-local", "executor": "coder-local"})
        manager.load_model("planner")
        client.load_model.assert_called_once_with("planner-local", keep_alive="2m")
        self.assertEqual(manager.active_model, "planner-local")
        manager.unload_model("planner")
        client.unload_model.assert_called_once_with("planner-local")
        self.assertIsNone(manager.active_model)

    def test_failed_unload_prevents_model_switch(self):
        client = Mock()
        client.chat.return_value = "ok"
        client.unload_model.side_effect = Exception("unload failed")
        # OllamaClient unload errors are normally OllamaError; any unexpected
        # exception is surfaced by this mock to make sure switch never happens.
        manager = ModelManager(client, {"planner": "p", "executor": "e"})
        manager.chat("planner", [{"role": "user", "content": "a"}])
        with self.assertRaises(Exception):
            manager.chat("executor", [{"role": "user", "content": "b"}])
        self.assertEqual(client.chat.call_count, 1)


class ModelResourceGuardTests(unittest.TestCase):
    def test_reusing_an_active_model_does_not_repeat_preflight(self):
        client = Mock()
        client.chat.return_value = "answer"
        client.chat_stream.return_value = iter(["token"])
        manager = ModelManager(client, {"planner": "main"})
        manager._active_model = "main"
        with unittest.mock.patch.object(manager, "_check_resource_budget") as guard:
            self.assertEqual(manager.chat("planner", [{"role": "user", "content": "hi"}]), "answer")
            self.assertEqual(list(manager.chat_stream("planner", [{"role": "user", "content": "hi"}])), ["token"])
        guard.assert_not_called()

    def test_free_pagefile_allows_ollama_to_attempt_cpu_offload(self):
        import psutil
        client = Mock()
        client.get_model_size.return_value = 12 * 1024**3
        client.chat.return_value = "answer"
        manager = ModelManager(client, {"planner": "large-model"})
        memory = Mock(available=512 * 1024**2)
        swap = Mock(free=24 * 1024**3)
        with (
            unittest.mock.patch.object(psutil, "virtual_memory", return_value=memory),
            unittest.mock.patch.object(psutil, "swap_memory", return_value=swap),
            unittest.mock.patch("core.model_manager.subprocess.run", side_effect=FileNotFoundError),
        ):
            self.assertEqual(manager.chat("planner", [{"role":"user","content":"hello"}]), "answer")
        client.chat.assert_called_once()

    def test_model_that_exceeds_available_memory_is_not_sent_to_ollama(self):
        import psutil
        client = Mock()
        client.get_model_size.return_value = 12 * 1024**3
        manager = ModelManager(client, {"planner": "large-model"})
        memory = Mock(available=512 * 1024**2)
        with (
            unittest.mock.patch.object(psutil, "virtual_memory", return_value=memory),
            unittest.mock.patch.object(psutil, "swap_memory", return_value=Mock(free=0)),
            unittest.mock.patch("core.model_manager.subprocess.run", side_effect=FileNotFoundError),
        ):
            with self.assertRaises(ModelError):
                manager.chat("planner", [{"role": "user", "content": "hello"}])
        client.chat.assert_not_called()


class PluginTests(unittest.TestCase):
    def test_example_manifest_loads_and_registers_tool(self):
        root = Path(__file__).resolve().parents[1]
        policy = PermissionManager({"capabilities": {}})
        registry = ToolRegistry(policy)
        manager = PluginManager(
            root=root,
            plugin_settings={"plugin_dirs": ["plugins"], "enabled": {"example.echo": True}},
            tool_registry=registry,
            event_bus=EventBus(),
        )
        loaded = manager.load_enabled_plugins()
        self.assertIn("example.echo", loaded)
        self.assertIn("example.echo", {item["id"] for item in registry.list_tools()})
        manager.disable("example.echo")



class DynamicPluginLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.previous_local_app_data = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(self.root / "localappdata")
        self.plugin_root = self.root / "plugins"
        self.plugin_root.mkdir()
        self.registry = ToolRegistry(PermissionManager({"capabilities": {}}))
        self.manager = PluginManager(
            root=self.root, plugin_settings={"plugin_dirs": ["plugins"]},
            tool_registry=self.registry, event_bus=EventBus(),
        )

    def tearDown(self):
        for plugin_id in list(self.manager.modules):
            try:
                self.manager.disable(plugin_id)
            except Exception:
                pass
        if self.previous_local_app_data is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self.previous_local_app_data
        self.temp.cleanup()

    def _write_plugin(self, folder: Path, plugin_id="test.dynamic"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "plugin.json").write_text(
            __import__("json").dumps({
                "id": plugin_id, "name": "Dynamic", "description": "test",
                "version": "1.0.0", "nova_version": ">=0.3.0",
                "entrypoint": "main.py:create_plugin", "dependencies": [],
                "permissions": [], "tools": [{"id": plugin_id + ".run"}]
            }), encoding="utf-8")
        (folder / "main.py").write_text(
            "from interfaces.plugin_interface import ToolDefinition\n"
            "class P:\n"
            " def register(self, context):\n"
            "  context.register_tool(ToolDefinition(id='" + plugin_id + ".run', plugin_id=context.plugin_id, description='test', handler=lambda data, ctx: {'ok': True}))\n"
            "def create_plugin(context): return P()\n", encoding="utf-8")

    def test_plugin_can_import_sibling_module_and_shutdown_on_disable(self):
        folder = self.plugin_root / "sibling"
        folder.mkdir(parents=True)
        (folder / "plugin.json").write_text(
            __import__("json").dumps({
                "id": "test.sibling", "name": "Sibling", "description": "sibling imports",
                "version": "1.0.0", "entrypoint": "main.py:create_plugin",
                "permissions": [], "tools": [{"id": "test.sibling.run"}]
            }), encoding="utf-8")
        (folder / "helper.py").write_text('DESCRIPTION = "loaded from sibling module"\n', encoding="utf-8")
        (folder / "main.py").write_text(
            "from interfaces.plugin_interface import ToolDefinition\n"
            "from . import helper\n"
            "class P:\n"
            " def __init__(self, context): self.context = context\n"
            " def register(self, context):\n"
            "  context.register_tool(ToolDefinition(id='test.sibling.run', plugin_id=context.plugin_id, description=helper.DESCRIPTION, handler=lambda data, ctx: {'ok': True}))\n"
            " def shutdown(self):\n"
            "  (self.context.plugin_dir / 'shutdown.marker').write_text('stopped', encoding='utf-8')\n"
            "def create_plugin(context): return P(context)\n", encoding="utf-8")
        self.manager.scan()
        self.manager.enable("test.sibling")
        tool = next(x for x in self.registry.list_tools() if x["id"] == "test.sibling.run")
        self.assertEqual(tool["description"], "loaded from sibling module")
        self.manager.disable("test.sibling")
        self.assertEqual((folder / "shutdown.marker").read_text(encoding="utf-8"), "stopped")
        module_prefix = "nova_plugin_test_sibling_"
        self.assertFalse(any(name.startswith(module_prefix) for name in __import__("sys").modules))

    def test_presentation_studio_manifest_matches_nova_plugin_contract(self):
        import yaml
        root = Path(__file__).resolve().parents[1]
        manifest = yaml.safe_load(
            (root / "packaging/nova_presentation_studio/plugin.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["id"], "nova.presentation.studio")
        self.assertEqual(manifest["entrypoint"], "plugin.py:create_plugin")
        self.assertEqual(manifest["dependencies"], [])
        self.assertEqual(set(manifest["permissions"]), {"filesystem.read", "filesystem.write"})
        self.assertFalse(manifest["enabled"])

    def test_external_plugin_discovery_enable_tool_and_disable(self):
        self._write_plugin(self.plugin_root / "dynamic")
        self.assertEqual(self.manager.scan()[0]["status"], "disabled")
        self.manager.enable("test.dynamic")
        self.assertIn("test.dynamic.run", {x["id"] for x in self.registry.list_tools()})
        self.assertEqual(self.registry.execute("test.dynamic.run", {}), {"ok": True})
        self.manager.disable("test.dynamic")
        self.assertNotIn("test.dynamic.run", {x["id"] for x in self.registry.list_tools()})

    def test_zip_install_and_rescan(self):
        archive = self.root / "plugin.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("zipplug/plugin.json", __import__("json").dumps({
                "id":"test.zipped","name":"Zipped","description":"zip","version":"1.0.0",
                "entrypoint":"main.py:create_plugin","permissions":[],"tools":[]}))
            z.writestr("zipplug/main.py", "def create_plugin(context): return object()\n")
        installed = self.manager.install_zip(archive)
        self.assertEqual(installed["id"], "test.zipped")
        self.assertEqual(self.manager.scan()[0]["id"], "test.zipped")

    def test_enabled_plugin_is_reloaded_by_new_manager(self):
        self._write_plugin(self.plugin_root / "reloadable")
        self.manager.scan()
        self.manager.enable("test.dynamic")
        second_registry = ToolRegistry(PermissionManager({"capabilities": {}}))
        second = PluginManager(
            root=self.root, plugin_settings={"plugin_dirs": ["plugins"]},
            tool_registry=second_registry, event_bus=EventBus(),
        )
        self.assertIn("test.dynamic", second.load_enabled_plugins())
        self.assertIn("test.dynamic.run", {x["id"] for x in second_registry.list_tools()})
        second.disable("test.dynamic")

    def test_plugin_enablement_is_persisted(self):
        import json
        self._write_plugin(self.plugin_root / "persistent")
        self.manager.scan()
        self.manager.enable("test.dynamic")
        state = json.loads(self.manager.state_path.read_text(encoding="utf-8"))
        self.assertTrue(state["enabled"]["test.dynamic"])
        self.manager.disable("test.dynamic")
        state = json.loads(self.manager.state_path.read_text(encoding="utf-8"))
        self.assertFalse(state["enabled"]["test.dynamic"])

    def test_zip_traversal_is_rejected(self):
        archive = self.root / "bad.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("../escape.txt", "no")
        with self.assertRaises(Exception):
            self.manager.install_zip(archive)

    def test_invalid_manifest_is_reported_without_execution(self):
        folder = self.plugin_root / "broken"
        folder.mkdir()
        (folder / "plugin.json").write_text('{"id":"bad","version":"not-a-version"}', encoding="utf-8")
        items = self.manager.scan()
        self.assertEqual(items[0]["status"], "error")
        self.assertTrue(items[0]["error"])


class PlannerTests(unittest.TestCase):
    def test_json_plan_parsing_and_invalid_route_normalization(self):
        self.assertEqual(Planner._parse_json('{"route":"code","task":"write tests"}')["route"], "code")
        self.assertIsNone(Planner._parse_json("not json"))
        planner = Planner(Mock())
        planner.model_manager.chat.return_value = '{"route":"surprise","final_answer":"hello"}'
        plan = planner.create_plan("hi", [])
        self.assertEqual(plan.route, "answer")
        self.assertEqual(plan.final_answer, "hello")


if __name__ == "__main__":
    unittest.main()
