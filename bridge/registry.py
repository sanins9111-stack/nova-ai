"""Persistent NOVA Bridge link registry and managed adapter scaffolds."""
from __future__ import annotations
import json
import logging
import os
from pathlib import Path
from typing import Any
from .analyzer import ProjectAnalyzer

class BridgeRegistry:
    def __init__(self, data_dir: Path, logger: logging.Logger | None = None, shared_root: Path | None = None) -> None:
        # Tests and embedded callers may supply an isolated data directory.
        # The desktop API explicitly supplies the cross-app NOVA shared root.
        selected_root = Path(shared_root) if shared_root is not None else Path(data_dir) / "bridge"
        selected_root = Path(os.environ.get("NOVA_BRIDGE_DATA_DIR", str(selected_root)))
        self.root = selected_root.expanduser().resolve()
        self.adapters = self.root / "adapters"
        self.manifests = self.root / "manifests"
        self.registry_file = self.root / "links.json"
        for folder in (self.root, self.adapters, self.manifests):
            folder.mkdir(parents=True, exist_ok=True)
        self.analyzer = ProjectAnalyzer()
        self.logger = logger or logging.getLogger(__name__)
        self._links: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            value = json.loads(self.registry_file.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                self._links = {str(k): v for k, v in value.items() if isinstance(v, dict)}
        except (OSError, ValueError, TypeError):
            self._links = {}

    def _save(self) -> None:
        temporary = self.registry_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._links, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.registry_file)

    def analyze(self, folder: str | Path) -> dict[str, Any]:
        return self.analyzer.analyze(folder)

    def list_links(self) -> list[dict[str, Any]]:
        result = []
        for item in self._links.values():
            record = dict(item)
            record["path_exists"] = Path(record["path"]).is_dir()
            result.append(record)
        return sorted(result, key=lambda item: item["name"].casefold())

    def link(self, folder: str | Path) -> dict[str, Any]:
        analysis = self.analyze(folder)
        plugin_id = analysis["id"]
        if plugin_id in self._links:
            return dict(self._links[plugin_id])
        native = analysis["connection"]["kind"] == "nova_plugin"
        adapter_dir = self.adapters / plugin_id
        manifest_path = self.manifests / (plugin_id + ".json")
        adapter_path = adapter_dir / "adapter.py"
        adapter_dir.mkdir(parents=True, exist_ok=True)
        item = {
            "id": plugin_id,
            "name": analysis["name"],
            "description": analysis["description"],
            "version": str(analysis.get("native_manifest", {}).get("version", "0.0.0")),
            "path": analysis["path"],
            "kind": analysis["connection"]["kind"],
            "compatibility": analysis["connection"]["compatibility"],
            "native_manifest": native,
            "core_plugin_id": str(analysis.get("native_manifest", {}).get("id")) if native else None,
            "permissions": [],
            "controller_model": None,
            "enabled": False,
            "status": "linked_disabled" if native else "manual_adapter_required",
            "reason": analysis["connection"]["reason"],
            "adapter_path": str(adapter_path),
            "manifest_path": str(manifest_path),
        }
        manifest = {
            "schema_version": 1, "id": plugin_id, "name": analysis["name"],
            "description": analysis["description"], "source_path": analysis["path"],
            "type": analysis["connection"]["kind"],
            "inputs": [t.get("input", {}) for t in analysis["tool_contracts"] if isinstance(t, dict)],
            "outputs": [t.get("output", {}) for t in analysis["tool_contracts"] if isinstance(t, dict)],
            "permissions": [], "dependencies": analysis["dependencies"],
            "adapter": str(adapter_path), "connection": analysis["connection"],
            "native_plugin": native,
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        if native:
            adapter_path.write_text(
                '"""NOVA Bridge native plugin locator; source remains untouched."""\n'
                + "SOURCE_PATH = " + repr(analysis["path"]) + "\n"
                + 'MODE = "native_nova_plugin"\n'
                + "EXECUTION_REQUIRES_EXPLICIT_ENABLE = True\n",
                encoding="utf-8",
            )
        else:
            adapter_path.write_text(self._adapter_template(analysis), encoding="utf-8")
        self._links[plugin_id] = item
        self._save()
        self.logger.info("NOVA Bridge linked %s (%s)", plugin_id, analysis["path"])
        return dict(item)

    def _adapter_template(self, analysis: dict[str, Any]) -> str:
        kind = analysis["connection"]["kind"]
        return (
            '"""Generated NOVA Bridge adapter scaffold. Review and implement explicitly.\n'
            'This scaffold never runs the source project automatically.\n"""\n'
            "from __future__ import annotations\n"
            "from typing import Any, Mapping\n\n"
            "class PluginAdapter:\n"
            "    adapter_id = " + repr(analysis["id"]) + "\n"
            "    adapter_kind = " + repr(kind) + "\n"
            "    source_path = " + repr(analysis["path"]) + "\n"
            "    def initialize(self, config: Mapping[str, Any]) -> None:\n"
            "        self.config = dict(config)\n"
            "    def healthcheck(self) -> bool:\n"
            "        return False  # Not connected until a reviewed adapter is implemented.\n"
            "    def invoke(self, operation: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:\n"
            '        raise NotImplementedError("Adapter requires an explicit, reviewed integration.")\n'
            "    def close(self) -> None:\n"
            "        return None\n"
        )

    def update_controller(self, plugin_id: str, model: str | None) -> dict[str, Any]:
        item = self._links.get(plugin_id)
        if not item:
            raise KeyError(plugin_id)
        item["controller_model"] = model.strip() if isinstance(model, str) and model.strip() else None
        self._save()
        return dict(item)

    def unlink(self, plugin_id: str) -> dict[str, Any]:
        item = self._links.pop(plugin_id, None)
        if item is None:
            raise KeyError(plugin_id)
        # Only files owned by NOVA Bridge are removed. Original project files are kept.
        for key in ("adapter_path", "manifest_path"):
            path = Path(item.get(key, "")).resolve()
            if path.is_relative_to(self.root):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    self.logger.exception("Could not remove Bridge artifact: %s", path)
        try:
            (self.adapters / plugin_id).rmdir()
        except OSError:
            pass
        self._save()
        self.logger.info("NOVA Bridge unlinked %s; source kept at %s", plugin_id, item["path"])
        return {"id": plugin_id, "source_path": item["path"], "source_preserved": True}
