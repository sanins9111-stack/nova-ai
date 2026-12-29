"""NOVA adapter for the original IBM-Labs/chuk-mcp-pptx MCP server."""
from __future__ import annotations

import re
from typing import Any

from .bridge import MCPBridge
from interfaces.plugin_interface import PluginContext, ToolDefinition


def _safe_schema(value: Any, *, root: bool = False) -> dict[str, Any]:
    """Keep the JSON-Schema subset NOVA's ToolRegistry validates."""
    allowed = {
        "type", "required", "properties", "items", "enum", "minimum", "maximum",
        "minLength", "maxLength", "minItems", "maxItems", "additionalProperties", "pattern",
    }
    if not isinstance(value, dict):
        return {"type": "object"}
    result = {key: item for key, item in value.items() if key in allowed}
    properties = result.get("properties")
    if isinstance(properties, dict):
        result["properties"] = {str(key): _safe_schema(item) for key, item in properties.items() if isinstance(item, dict)}
    if isinstance(result.get("items"), dict):
        result["items"] = _safe_schema(result["items"])
    if root and "type" not in result:
        result["type"] = "object"
    return result


def _tool_permissions(name: str) -> tuple[str, ...]:
    lowered = name.lower()
    permissions: list[str] = []
    if "save" in lowered or "export" in lowered:
        permissions.append("filesystem.write")
    # Image components and template importers may read local image/template paths.
    if name in {"pptx_add_component", "pptx_populate_placeholder"} or "import_template" in lowered:
        permissions.append("filesystem.read")
    return tuple(permissions)


class PresentationStudioPlugin:
    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.bridge = MCPBridge(context.plugin_dir, dict(context.config), context.logger)

    def register(self, context: PluginContext) -> None:
        tools = self.bridge.start()
        for item in tools:
            upstream_name = str(item["name"])
            tool_id = "presentation.studio." + re.sub(r"[^a-zA-Z0-9_.-]", "_", upstream_name)
            description = str(item.get("description") or f"Chuk PowerPoint operation: {upstream_name}")
            schema = _safe_schema(item.get("input_schema") or item.get("inputSchema"), root=True)
            permissions = _tool_permissions(upstream_name)

            def handler(data, _tool_context, engine_tool=upstream_name):
                return self.bridge.call_tool(engine_tool, dict(data))

            context.register_tool(ToolDefinition(
                id=tool_id,
                plugin_id=context.plugin_id,
                description=f"[NOVA Presentation Studio] {description}",
                handler=handler,
                permissions=permissions,
                input_schema=schema,
                output_schema={"type": "object"},
            ))

        context.register_tool(ToolDefinition(
            id="presentation.studio.engine_status",
            plugin_id=context.plugin_id,
            description="Check the local Chuk PowerPoint MCP process, engine and output folders.",
            handler=lambda _data, _tool_context: self.bridge.status(),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            output_schema={"type": "object"},
        ))
        context.logger.info("NOVA Presentation Studio registered %d upstream MCP tools.", len(tools))

    def shutdown(self) -> None:
        self.bridge.shutdown()


def create_plugin(context: PluginContext) -> PresentationStudioPlugin:
    return PresentationStudioPlugin(context)
