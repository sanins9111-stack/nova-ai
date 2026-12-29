"""Example plugin: a pure in-process echo tool with no external permissions."""
from __future__ import annotations
from typing import Any, Mapping

from interfaces.plugin_interface import PluginContext, ToolContext, ToolDefinition


def _echo(input_data: Mapping[str, Any], context: ToolContext) -> dict[str, str]:
    message = str(input_data.get("message", ""))
    context.logger.info("Example echo plugin invoked")
    return {"message": message}


class ExampleEchoPlugin:
    def register(self, context: PluginContext) -> None:
        context.register_tool(
            ToolDefinition(
                id="example.echo",
                plugin_id=context.plugin_id,
                description="Return the supplied message unchanged. Useful only for testing plugin wiring.",
                handler=_echo,
                permissions=(),
                input_schema={
                    "type": "object",
                    "properties": {"message": {"type": "string"}},
                    "required": ["message"],
                },
            )
        )


def create_plugin(context: PluginContext) -> ExampleEchoPlugin:
    return ExampleEchoPlugin()
