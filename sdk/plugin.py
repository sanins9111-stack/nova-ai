"""Stable import surface for third-party NOVA Python plugins."""
from __future__ import annotations
from interfaces.plugin_interface import PluginContext, ToolContext, ToolDefinition, PluginInterface

class NovaPlugin(PluginInterface):
    """Subclass and implement register(context) to publish ToolDefinition objects."""
    def register(self, context: PluginContext) -> None:
        raise NotImplementedError
