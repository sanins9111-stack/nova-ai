"""Central tool registry. Tools are callable only after manifest and policy checks."""
from __future__ import annotations

import logging
import re
from typing import Any, Mapping

from interfaces.plugin_interface import ToolContext, ToolDefinition
from core.exceptions import ToolError, PluginError
from core.permission_manager import PermissionManager


def _validate_contract(value: Any, schema: Mapping[str, Any] | None, path: str) -> None:
    """Validate the common JSON-Schema contract subset without a runtime dependency."""
    if not schema:
        return
    if not isinstance(schema, Mapping):
        raise ToolError(f"Invalid schema for {path}: schema must be an object")

    expected = schema.get("type")
    if isinstance(expected, str):
        expected = [expected]
    if expected:
        checks = {
            "object": lambda item: isinstance(item, Mapping),
            "array": lambda item: isinstance(item, (list, tuple)),
            "string": lambda item: isinstance(item, str),
            "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
            "number": lambda item: isinstance(item, (int, float)) and not isinstance(item, bool),
            "boolean": lambda item: isinstance(item, bool),
            "null": lambda item: item is None,
        }
        if not any(kind in checks and checks[kind](value) for kind in expected):
            raise ToolError(f"Invalid {path}: expected JSON type {', '.join(expected)}")

    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"Invalid {path}: value is not one of the allowed enum values")

    if isinstance(value, Mapping):
        required = schema.get("required", [])
        for key in required:
            if key not in value:
                raise ToolError(f"Invalid {path}: required property '{key}' is missing")
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise ToolError(f"Invalid schema for {path}: properties must be an object")
        if schema.get("additionalProperties") is False:
            unknown = set(value) - set(properties)
            if unknown:
                raise ToolError(f"Invalid {path}: unexpected properties {sorted(unknown)}")
        for key, child_schema in properties.items():
            if key in value:
                _validate_contract(value[key], child_schema, f"{path}.{key}")

    elif isinstance(value, (list, tuple)):
        if len(value) < int(schema.get("minItems", 0)):
            raise ToolError(f"Invalid {path}: fewer than minItems")
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            raise ToolError(f"Invalid {path}: more than maxItems")
        item_schema = schema.get("items")
        if item_schema:
            for index, item in enumerate(value):
                _validate_contract(item, item_schema, f"{path}[{index}]")

    elif isinstance(value, str):
        if len(value) < int(schema.get("minLength", 0)):
            raise ToolError(f"Invalid {path}: string is shorter than minLength")
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            raise ToolError(f"Invalid {path}: string is longer than maxLength")
        pattern = schema.get("pattern")
        if pattern and re.search(str(pattern), value) is None:
            raise ToolError(f"Invalid {path}: string does not match the required pattern")

    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolError(f"Invalid {path}: number is below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ToolError(f"Invalid {path}: number is above maximum")


class ToolRegistry:
    def __init__(self, permission_manager: PermissionManager, logger: logging.Logger | None = None) -> None:
        self.permission_manager = permission_manager
        self.logger = logger or logging.getLogger(__name__)
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition, *, declared_permissions: set[str] | None = None) -> None:
        if definition.id in self._tools:
            raise PluginError(f"Duplicate tool id: {definition.id}")
        declared = declared_permissions or set()
        missing = set(definition.permissions) - declared
        if missing:
            raise PluginError(
                f"Tool '{definition.id}' requests permissions not declared in its plugin manifest: {sorted(missing)}"
            )
        self._tools[definition.id] = definition
        self.logger.info("Registered tool %s from plugin %s", definition.id, definition.plugin_id)

    def unregister(self, tool_id: str) -> None:
        """Remove one dynamically registered tool, for example when an MCP server disconnects."""
        self._tools.pop(tool_id, None)

    def unregister_plugin(self, plugin_id: str) -> None:
        """Remove every tool owned by a plugin when it is disabled or removed."""
        for tool_id in [key for key, value in self._tools.items() if value.plugin_id == plugin_id]:
            self._tools.pop(tool_id, None)

    def list_tools(self) -> list[dict[str, str]]:
        return [
            {"id": tool.id, "description": tool.description, "plugin_id": tool.plugin_id}
            for tool in sorted(self._tools.values(), key=lambda item: item.id)
        ]

    def describe_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "id": tool.id,
                "plugin_id": tool.plugin_id,
                "description": tool.description,
                "input_schema": tool.input_schema,
                "output_schema": tool.output_schema,
                "permissions": list(tool.permissions),
            }
            for tool in sorted(self._tools.values(), key=lambda item: item.id)
        ]

    def execute(self, tool_id: str, input_data: Mapping[str, Any]) -> Any:
        definition = self._tools.get(tool_id)
        if definition is None:
            raise ToolError(f"Tool '{tool_id}' is not registered")
        if not isinstance(input_data, Mapping):
            raise ToolError("Tool input must be a JSON object")
        self.permission_manager.authorize(tool_id, definition.permissions)
        _validate_contract(input_data, definition.input_schema, f"input for tool '{tool_id}'")
        context = ToolContext(logger=self.logger, plugin_id=definition.plugin_id)
        try:
            result = definition.handler(dict(input_data), context)
            if definition.output_schema:
                _validate_contract(result, definition.output_schema, f"output from tool '{tool_id}'")
            return result
        except ToolError:
            raise
        except Exception as exc:
            self.logger.exception("Tool execution failed: %s", tool_id)
            raise ToolError(f"Tool '{tool_id}' failed: {exc}") from exc
