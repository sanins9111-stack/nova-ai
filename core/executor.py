"""Executor role: performs specialist reasoning/code generation, not local code execution."""
from __future__ import annotations

import json
from typing import Any, Mapping

from core.model_manager import ModelManager


class Executor:
    def __init__(self, model_manager: ModelManager) -> None:
        self.model_manager = model_manager

    def stream_task(self, task: str, cancel_event=None):
        messages = [
            {"role": "system", "content": "You are NOVA's specialist coding executor. Solve the assigned task and return code or a clear explanation. Do not claim to run code or modify files unless a tool confirms it."},
            {"role": "user", "content": task},
        ]
        yield from self.model_manager.chat_stream("executor", messages, cancel_event=cancel_event)


    def select_tool(self, task: str, tools) -> dict[str, Any] | None:
        """Select a registered NOVA ToolRegistry entry or return None for code generation."""
        available = [
            {
                "id": str(item["id"]),
                "description": str(item.get("description", ""))[:1800],
                "input_schema": item.get("input_schema") or {"type": "object"},
                "permissions": item.get("permissions", []),
            }
            for item in tools
            if isinstance(item, Mapping) and item.get("id")
        ][:120]
        if not available:
            return None
        messages = [
            {
                "role": "system",
                "content": (
                    "You are NOVA Coder's tool router. Use a tool only when one registered tool "
                    "directly helps complete the user's task. Return a JSON object with route='tool' "
                    "and exact tool_name plus tool_input, or route='code'. Only choose tool IDs "
                    "listed below. Never invent tools or arguments. Tool permissions will be "
                    "validated by NOVA after selection; selecting a tool does not authorize it."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Task:\\n" + task + "\\n\\nRegistered tools:\\n"
                    + json.dumps(available, ensure_ascii=False)
                ),
            },
        ]
        try:
            raw = self.model_manager.chat("executor", messages, response_format="json").strip()
            if raw.startswith("```"):
                raw = raw.strip("`")
                if raw.lower().startswith("json"):
                    raw = raw[4:].strip()
            result = json.loads(raw)
            if not isinstance(result, dict) or result.get("route") != "tool":
                return None
            name = result.get("tool_name")
            arguments = result.get("tool_input", {})
            known = {item["id"] for item in available}
            if not isinstance(name, str) or name not in known or not isinstance(arguments, dict):
                self.model_manager.logger.warning("Coder returned an unknown tool or invalid tool arguments.")
                return None
            return {"tool_name": name, "tool_input": arguments}
        except Exception as exc:
            self.model_manager.logger.warning("Coder tool selection failed; falling back to code generation: %s", exc)
            return None
    def execute_task(self, task: str) -> str:
        messages = [
            {"role": "system", "content": "You are NOVA's specialist coding executor. Solve the assigned task and return the result, code, or a clear explanation. Do not claim to have run code or changed files unless a provided tool result confirms it. Local command execution is not enabled in this scaffold."},
            {"role": "user", "content": task},
        ]
        return self.model_manager.chat("executor", messages).strip()
