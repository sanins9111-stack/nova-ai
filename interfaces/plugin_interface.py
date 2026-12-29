"""Plugin extension contracts and registration context."""
from __future__ import annotations
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol


@dataclass(frozen=True)
class ToolContext:
    logger: logging.Logger
    plugin_id: str


@dataclass(frozen=True)
class ToolDefinition:
    id: str
    plugin_id: str
    description: str
    handler: Callable[[Mapping[str, Any], ToolContext], Any]
    permissions: tuple[str, ...] = ()
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class PluginContext:
    plugin_id: str
    logger: logging.Logger
    plugin_dir: Path
    config: Mapping[str, Any]
    register_tool: Callable[[ToolDefinition], None]
    unregister_tool: Callable[[str], None] | None = None
    authorize: Callable[[str, tuple[str, ...]], None] | None = None
    permission_policy: Mapping[str, Any] | None = None


class PluginInterface(Protocol):
    def register(self, context: PluginContext) -> None: ...
