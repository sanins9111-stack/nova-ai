"""Executor role: performs specialist reasoning/code generation, not local code execution."""
from __future__ import annotations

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

    def execute_task(self, task: str) -> str:
        messages = [
            {"role": "system", "content": "You are NOVA's specialist coding executor. Solve the assigned task and return the result, code, or a clear explanation. Do not claim to have run code or changed files unless a provided tool result confirms it. Local command execution is not enabled in this scaffold."},
            {"role": "user", "content": task},
        ]
        return self.model_manager.chat("executor", messages).strip()
