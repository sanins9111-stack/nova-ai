"""Manifest-driven local plugin discovery and loading."""
from __future__ import annotations

import importlib.util
import hashlib
import logging
import re
import sys
from pathlib import Path
from typing import Any

import yaml

from core.exceptions import PluginError
from core.event_bus import EventBus
from core.tool_registry import ToolRegistry
from interfaces.plugin_interface import PluginContext

_REQUIRED_FIELDS = {
    "name", "id", "version", "description", "repository", "license",
    "entrypoint", "dependencies", "capabilities", "permissions", "enabled",
}
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


class PluginManager:
    def __init__(
        self,
        *,
        root: Path,
        plugin_settings: dict[str, Any],
        tool_registry: ToolRegistry,
        event_bus: EventBus,
        logger: logging.Logger | None = None,
    ) -> None:
        self.root = root.resolve()
        self.plugin_settings = plugin_settings
        self.tool_registry = tool_registry
        self.event_bus = event_bus
        self.logger = logger or logging.getLogger(__name__)
        self.plugin_dirs = plugin_settings.get("plugin_dirs", ["plugins"])
        self.overrides = plugin_settings.get("enabled", {})
        if not isinstance(self.overrides, dict):
            self.overrides = {}

    def load_enabled_plugins(self) -> list[str]:
        loaded: list[str] = []
        for relative_dir in self.plugin_dirs:
            base = (self.root / str(relative_dir)).resolve()
            if not base.is_relative_to(self.root) or not base.is_dir():
                self.logger.warning("Ignoring invalid plugin directory: %s", relative_dir)
                continue
            for plugin_dir in sorted(path for path in base.iterdir() if path.is_dir()):
                manifest_path = plugin_dir / "plugin.yaml"
                if not manifest_path.is_file():
                    continue
                try:
                    manifest = self._read_manifest(manifest_path)
                    enabled = bool(manifest["enabled"]) and bool(self.overrides.get(manifest["id"], True))
                    if not enabled:
                        continue
                    self._check_dependencies(manifest["dependencies"])
                    self._load_plugin(plugin_dir, manifest)
                    loaded.append(manifest["id"])
                    self.event_bus.publish("plugin.loaded", {"plugin_id": manifest["id"]})
                    self.logger.info("Loaded plugin %s v%s", manifest["id"], manifest["version"])
                except Exception as exc:
                    self.logger.exception("Plugin in %s was not loaded: %s", plugin_dir, exc)
                    self.event_bus.publish("plugin.failed", {"path": str(plugin_dir), "error": str(exc)})
        return loaded

    def _read_manifest(self, path: Path) -> dict[str, Any]:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise PluginError(f"Cannot read plugin manifest {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise PluginError(f"Manifest must be a YAML mapping: {path}")
        missing = _REQUIRED_FIELDS - set(data)
        if missing:
            raise PluginError(f"Manifest is missing required fields: {sorted(missing)}")
        if not _VERSION_RE.match(str(data["version"])):
            raise PluginError(f"Plugin version must be semantic x.y.z: {data['version']}")
        for field in ("dependencies", "capabilities", "permissions"):
            if not isinstance(data[field], list):
                raise PluginError(f"Manifest field '{field}' must be a list")
        if not isinstance(data["enabled"], bool):
            raise PluginError("Manifest field 'enabled' must be boolean")
        return data

    @staticmethod
    def _check_dependencies(dependencies: list[Any]) -> None:
        missing = []
        for dependency in dependencies:
            package = str(dependency).strip()
            if not package:
                continue
            # Manifest dependencies may contain PEP 508 version constraints.
            import_name = re.split(r"[<>=!~;\[]", package, maxsplit=1)[0].strip()
            import_name = import_name.replace("-", "_")
            try:
                if importlib.util.find_spec(import_name) is None:
                    missing.append(package)
            except (ImportError, ValueError):
                missing.append(package)
        if missing:
            raise PluginError(f"Missing plugin dependencies: {', '.join(missing)}. Install them manually.")

    @staticmethod
    def _read_plugin_config(path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise PluginError(f"Cannot read plugin config {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise PluginError(f"Plugin config must be a YAML mapping: {path}")
        return data

    def _load_plugin(self, plugin_dir: Path, manifest: dict[str, Any]) -> None:
        module_part, separator, factory_name = str(manifest["entrypoint"]).partition(":")
        if not separator or not module_part.endswith(".py") or not factory_name:
            raise PluginError("entrypoint must use the form 'module.py:factory_name'")
        module_path = (plugin_dir / module_part).resolve()
        if not module_path.is_relative_to(plugin_dir.resolve()) or not module_path.is_file():
            raise PluginError(f"Plugin entrypoint file not found or outside plugin directory: {module_part}")
        safe_id = re.sub(r"[^a-zA-Z0-9_]", "_", str(manifest["id"]))
        suffix = hashlib.sha1(str(manifest["id"]).encode("utf-8")).hexdigest()[:8]
        module_name = f"nova_plugin_{safe_id}_{suffix}"
        spec = importlib.util.spec_from_file_location(module_name, module_path)
        if spec is None or spec.loader is None:
            raise PluginError(f"Cannot import plugin entrypoint: {module_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
            factory = getattr(module, factory_name, None)
            if not callable(factory):
                raise PluginError(f"Factory '{factory_name}' is not callable")
            permissions = {str(item) for item in manifest["permissions"]}
            plugin_config = self._read_plugin_config(plugin_dir / "config.yaml")
            context = PluginContext(
                plugin_id=str(manifest["id"]),
                logger=self.logger,
                plugin_dir=plugin_dir,
                config=plugin_config,
                register_tool=lambda definition: self.tool_registry.register(
                    definition, declared_permissions=permissions
                ),
            )
            plugin = factory(context)
            register = getattr(plugin, "register", None)
            if not callable(register):
                raise PluginError("Plugin instance must define register(context)")
            register(context)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
