"""Planner/manager role: classify intent and select a route, never bypasses policy."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.exceptions import ModelError
from core.model_manager import ModelManager


@dataclass(frozen=True)
class Plan:
    route: str
    task: str = ""
    tool_name: str = ""
    tool_input: dict[str, Any] | None = None
    final_answer: str = ""


class Planner:
    SYSTEM_PROMPT = """You are NOVA's central planner. Return exactly one JSON object.
Choose route 'answer' for normal conversation, 'code' when a coding/specialist task should be delegated to the coding model, or 'tool' only when one listed tool clearly performs the requested operation. Never invent tool names. Tool availability is not permission: execution is independently checked by the host. Do not claim a tool ran. Schema: {\"route\":\"answer|code|tool\",\"task\":\"...\",\"tool_name\":\"...\",\"tool_input\":{},\"final_answer\":\"...\"}. For route=answer, put the user-facing response in final_answer."""

    def __init__(self, model_manager: ModelManager) -> None:
        self.model_manager = model_manager

    def create_plan(self, request: str, tools: Sequence[Mapping[str, Any]]) -> Plan:
        tool_description = json.dumps(list(tools), ensure_ascii=False)
        messages = [
            {"role": "system", "content": self.SYSTEM_PROMPT},
            {"role": "user", "content": f"User request:\n{request}\n\nAvailable tools (reference only):\n{tool_description}"},
        ]
        raw = self.model_manager.chat("planner", messages, response_format="json")
        data = self._parse_json(raw)
        if data is None:
            # Fail closed to a plain manager response; do not infer a tool call.
            return Plan(route="answer", final_answer=raw.strip())
        route = str(data.get("route", "answer")).lower()
        if route not in {"answer", "code", "tool"}:
            route = "answer"
        tool_input = data.get("tool_input", {})
        if not isinstance(tool_input, dict):
            tool_input = {}
        return Plan(
            route=route,
            task=str(data.get("task", "")),
            tool_name=str(data.get("tool_name", "")),
            tool_input=tool_input,
            final_answer=str(data.get("final_answer", "")),
        )

    def stream_answer(self, request: str, cancel_event=None):
        messages = [
            {"role": "system", "content": "You are NOVA, a helpful local AI assistant. Answer clearly in the user's language. Use Markdown when useful."},
            {"role": "user", "content": request},
        ]
        yield from self.model_manager.chat_stream("planner", messages, cancel_event=cancel_event)

    def finalize(self, original_request: str, outcome: str, route_label: str) -> str:
        messages = [
            {"role": "system", "content": "You are NOVA's manager. Produce a concise, accurate user-facing answer based only on the request and supplied result. Never claim actions beyond the supplied result."},
            {"role": "user", "content": f"Original request:\n{original_request}\n\nRoute: {route_label}\nResult:\n{outcome}\n\nPrepare the final response."},
        ]
        return self.model_manager.chat("planner", messages).strip()

    @staticmethod
    def _parse_json(raw: str) -> dict[str, Any] | None:
        candidate = raw.strip()
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            start, end = candidate.find("{"), candidate.rfind("}")
            if start < 0 or end <= start:
                return None
            try:
                value = json.loads(candidate[start : end + 1])
            except json.JSONDecodeError:
                return None
        return value if isinstance(value, dict) else None
