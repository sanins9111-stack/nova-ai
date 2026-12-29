"""Contract for tools exposed to the NOVA planner."""
from __future__ import annotations
from typing import Any, Mapping, Protocol
from interfaces.plugin_interface import ToolContext


class ToolInterface(Protocol):
    id: str
    description: str
    permissions: tuple[str, ...]

    def __call__(self, input_data: Mapping[str, Any], context: ToolContext) -> Any: ...
