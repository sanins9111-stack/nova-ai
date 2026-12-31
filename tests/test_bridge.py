from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path

from bridge.analyzer import ProjectAnalyzer
from bridge.registry import BridgeRegistry
from core.event_bus import EventBus
from core.permission_manager import PermissionManager
from core.plugin_manager import PluginManager
from core.tool_registry import ToolRegistry


class ProjectAnalyzerTests(unittest.TestCase):
    def test_detects_python_node_docker_openapi_and_readme_without_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "README.md").write_text("# Demo project\nA local utility.\n", encoding="utf-8")
            (root / "requirements.txt").write_text("fastapi>=0.1\ntorch\n", encoding="utf-8")
            (root / "package.json").write_text(json.dumps({"devDependencies": {"typescript": "^5"}, "scripts": {"build": "vite build"}}), encoding="utf-8")
            (root / "Dockerfile").write_text("FROM python:3.11\n", encoding="utf-8")
            (root / "openapi.yaml").write_text("openapi: 3.0.0\n", encoding="utf-8")
            marker = root / "executed.txt"
            (root / "main.py").write_text("from pathlib import Path\nPath('executed.txt').write_text('bad')\n", encoding="utf-8")
            result = ProjectAnalyzer().analyze(root)
            self.assertIn("Python", result["technologies"])
            self.assertIn("Node.js", result["technologies"])
            self.assertIn("TypeScript", result["technologies"])
            self.assertIn("Docker", result["technologies"])
            self.assertTrue(result["interfaces"]["rest_api"])
            self.assertEqual(result["ai"]["assessment"], "likely_internal_ai")
            self.assertFalse(result["scan"]["executed_project_code"])
            self.assertFalse(marker.exists())

    def test_invalid_folder_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                ProjectAnalyzer().analyze(Path(temp) / "missing")

    def test_native_nova_manifest_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "plugin.json").write_text(json.dumps({
                "id": "demo.native", "name": "Demo", "version": "1.0.0",
                "description": "Demo plugin", "entrypoint": "main.py:create_plugin",
                "permissions": [], "tools": []
            }), encoding="utf-8")
            (root / "main.py").write_text("def create_plugin(context): return object()\n", encoding="utf-8")
            result = ProjectAnalyzer().analyze(root)
            self.assertEqual(result["connection"]["kind"], "nova_plugin")
            self.assertTrue(result["interfaces"]["native_nova_plugin"])


class BridgeRegistryTests(unittest.TestCase):
    def test_link_creates_managed_manifest_and_adapter_without_mutating_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "source-project"
            root.mkdir()
            source = root / "main.py"
            source.write_text("print('hello')\n", encoding="utf-8")
            registry = BridgeRegistry(Path(temp) / "user-data")
            link = registry.link(root)
            self.assertEqual(link["status"], "manual_adapter_required")
            self.assertTrue(Path(link["manifest_path"]).is_file())
            self.assertTrue(Path(link["adapter_path"]).is_file())
            self.assertEqual(source.read_text(encoding="utf-8"), "print('hello')\n")
            self.assertFalse(link["enabled"])

    def test_unlink_removes_only_bridge_owned_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "original"
            root.mkdir()
            source = root / "README.md"
            source.write_text("keep me", encoding="utf-8")
            registry = BridgeRegistry(Path(temp) / "data")
            link = registry.link(root)
            result = registry.unlink(link["id"])
            self.assertTrue(result["source_preserved"])
            self.assertTrue(source.is_file())
            self.assertEqual(source.read_text(encoding="utf-8"), "keep me")
            self.assertEqual(registry.list_links(), [])

    def test_native_external_directory_can_be_detached_without_delete(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "external"
            root.mkdir()
            (root / "plugin.json").write_text(json.dumps({
                "id": "demo.external", "name": "External", "version": "1.0.0",
                "description": "Test", "entrypoint": "main.py:create_plugin",
                "permissions": [], "tools": []
            }), encoding="utf-8")
            (root / "main.py").write_text("def create_plugin(context): return object()\n", encoding="utf-8")
            local = Path(temp) / "local"
            manager = PluginManager(
                root=Path(temp),
                plugin_settings={"plugin_dirs": []},
                tool_registry=ToolRegistry(PermissionManager({"capabilities": {}})),
                event_bus=EventBus(),
            )
            manager.attach_external_directory(root)
            self.assertIn("demo.external", {x["id"] for x in manager.scan()})
            manager.detach_external_directory(root)
            self.assertTrue((root / "plugin.json").is_file())
            self.assertNotIn("demo.external", {x["id"] for x in manager.scan()})


if __name__ == "__main__":
    unittest.main()
