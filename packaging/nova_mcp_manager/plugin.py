"""NOVA parent plugin exposing a multi-server MCP manager."""
from __future__ import annotations

from typing import Any

from interfaces.plugin_interface import PluginContext, ToolDefinition
from .mcp_manager import MCPServerManager


class NOVAMCPManagerPlugin:
    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.manager = MCPServerManager(context, permission_policy=context.permission_policy or {})

    def register(self, context: PluginContext) -> None:
        self.manager.start_autostart()
        context.register_tool(ToolDefinition(
            id="mcp.manager.list_servers",
            plugin_id=context.plugin_id,
            description="List all configured MCP servers, connection states, server metadata and registered tool counts.",
            handler=lambda _data, _ctx: self.manager.list_servers(),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            output_schema={"type": "array", "items": {"type": "object"}},
        ))
        context.register_tool(ToolDefinition(
            id="mcp.manager.list_tools",
            plugin_id=context.plugin_id,
            description="List MCP tools currently exposed by connected servers, with their original names, descriptions and schemas.",
            handler=lambda data, _ctx: self.manager.list_tools(data.get("server_id")),
            input_schema={"type": "object", "properties": {"server_id": {"type": "string"}}, "additionalProperties": False},
            output_schema={"type": "array", "items": {"type": "object"}},
        ))
        context.register_tool(ToolDefinition(
            id="mcp.manager.get_logs",
            plugin_id=context.plugin_id,
            description="Read recent redacted logs for one configured MCP server.",
            handler=lambda data, _ctx: self.manager.get_logs(str(data["server_id"])),
            input_schema={"type": "object", "required": ["server_id"], "properties": {"server_id": {"type": "string"}}, "additionalProperties": False},
            output_schema={"type": "array", "items": {"type": "string"}},
        ))
        context.logger.info("NOVA MCP Manager loaded; %d saved servers found.", len(self.manager.list_servers()))

    def shutdown(self) -> None:
        self.manager.shutdown()


def create_plugin(context: PluginContext) -> NOVAMCPManagerPlugin:
    return NOVAMCPManagerPlugin(context)
