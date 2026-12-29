"""Executor role: performs specialist reasoning/code generation, not local code execution."""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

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


    def select_tool(self, task: str, tools: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
        """Let the coding model select a registered NOVA tool before generating code.

        Tool execution remains in Router/ToolRegistry; the model can only select
        IDs from the supplied registry snapshot and cannot execute arbitrary code.
        """
        available = [dict(item) for item in tools if isinstance(item, Mapping) and item.get("id")]
        if not available:
            return None
        messages = [
            {
                "role": "system",
                "content": (
                    "You are NOVA's coding executor. Decide whether one of the supplied local tools "
                    "directly performs the requested operation. Return exactly JSON with keys "
                    "route ('tool' or 'code'), tool_name, tool_input. Choose 'tool' only when an "
                    "available tool fully matches the task. Never invent tool IDs or arguments. "
                    "Otherwise choose 'code'. Selecting a tool does not grant permission; the host "
                    "will validate and authorize the call."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Task:\\n{task}\\n\\nRegistered NOVA tools (the only allowed IDs):\\n"
                    + json.dumps(available, ensure_ascii=False)
                ),
            },
        ]
        try:
            raw = self.model_manager.chat("executor", messages, response_format="json")
            candidate = raw.strip()
            if candidate.startswith("```"):
                candidate = candidate.strip("`").replace("json", "", 1).strip()
            data = json.loads(candidate)
            if not isinstance(data, dict) or str(data.get("route", "code")).lower() != "tool":
                return None
            tool_name = str(data.get("tool_name", ""))
            allowed = {str(item["id"]) for item in available}
            tool_input = data.get("tool_input", {})
            if tool_name not in allowed or not isinstance(tool_input, dict):
                return None
            return {"tool_name": tool_name, "tool_input": tool_input}
        except Exception:
            # A failed tool-selection pass must never prevent normal code generation.
            return None

    def execute_task(self, task: str) -> str:
        messages = [
            {"role": "system", "content": "You are NOVA's specialist coding executor. Solve the assigned task and return the result, code, or a clear explanation. Do not claim to have run code or changed files unless a provided tool result confirms it. Local command execution is not enabled in this scaffold."},
            {"role": "user", "content": task},
        ]
        return self.model_manager.chat("executor", messages).strip()
