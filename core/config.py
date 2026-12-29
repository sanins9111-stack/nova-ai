"""Configuration loading with safe YAML parsing and environment overrides."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from core.exceptions import ConfigurationError


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigurationError(f"Configuration file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError) as exc:
        raise ConfigurationError(f"Cannot read {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigurationError(f"Top-level YAML value in {path.name} must be a mapping")
    return data


@dataclass(frozen=True)
class AppConfig:
    root: Path
    ollama_base_url: str
    timeout_seconds: float
    keep_alive: str | int
    unload_on_shutdown: bool
    model_roles: dict[str, str]
    settings: dict[str, Any]
    permission_policy: dict[str, Any]
    plugin_settings: dict[str, Any]


def _load_env_file(path: Path) -> None:
    """Load a tiny KEY=VALUE .env file without overriding existing process vars."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key.replace("_", "").isalnum():
            os.environ.setdefault(key, value)


def load_config(root: Path) -> AppConfig:
    root = root.resolve()
    _load_env_file(root / ".env")
    model_data = _read_yaml(root / "configs" / "models.yaml")
    settings = _read_yaml(root / "configs" / "settings.yaml")
    if os.getenv("NOVA_LOG_LEVEL"):
        settings["log_level"] = os.environ["NOVA_LOG_LEVEL"]
    permissions = _read_yaml(root / "configs" / "permissions.yaml")
    plugins = _read_yaml(root / "configs" / "plugins.yaml")

    ollama = model_data.get("ollama", {})
    roles = model_data.get("roles", {})
    if not isinstance(ollama, dict) or not isinstance(roles, dict):
        raise ConfigurationError("models.yaml must define mapping sections: ollama and roles")
    if not roles.get("planner") or not roles.get("executor"):
        raise ConfigurationError("models.yaml must define roles.planner and roles.executor")

    base_url = os.getenv("NOVA_OLLAMA_BASE_URL", str(ollama.get("base_url", "http://127.0.0.1:11434"))).rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise ConfigurationError("Ollama base_url must start with http:// or https://")
    role_names = {str(key): str(value) for key, value in roles.items()}
    timeout_seconds = float(ollama.get("timeout_seconds", 180))
    if timeout_seconds <= 0:
        raise ConfigurationError("ollama.timeout_seconds must be greater than zero")
    return AppConfig(
        root=root,
        ollama_base_url=base_url,
        timeout_seconds=timeout_seconds,
        keep_alive=ollama.get("keep_alive", "2m"),
        unload_on_shutdown=bool(ollama.get("unload_on_shutdown", True)),
        model_roles=role_names,
        settings=settings,
        permission_policy=permissions,
        plugin_settings=plugins,
    )
