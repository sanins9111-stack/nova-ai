"""Thread-safe approval bridge between synchronous plugin handlers and the desktop UI."""
from __future__ import annotations

import threading
import uuid
from typing import Any


class PermissionBroker:
    """Block a sensitive tool until the local desktop user explicitly decides.

    This is deliberately fail-closed: requests expire, unknown IDs cannot be
    approved, and every permission request gets an independent decision.
    """

    def __init__(self, timeout_seconds: float = 120.0) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._pending: dict[str, dict[str, Any]] = {}

    def confirm(self, tool_id: str, permission: str, reason: str) -> bool:
        request_id = str(uuid.uuid4())
        finished = threading.Event()
        item: dict[str, Any] = {
            "id": request_id,
            "tool_id": str(tool_id),
            "permission": str(permission),
            "reason": str(reason),
            "approved": False,
            "event": finished,
        }
        with self._lock:
            self._pending[request_id] = item
        try:
            if not finished.wait(self.timeout_seconds):
                return False
            return bool(item["approved"])
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def list_pending(self) -> list[dict[str, str]]:
        with self._lock:
            return [
                {key: str(value) for key, value in item.items() if key != "event" and key != "approved"}
                for item in self._pending.values()
                if not item["event"].is_set()
            ]

    def decide(self, request_id: str, approved: bool) -> bool:
        with self._lock:
            item = self._pending.get(request_id)
            if item is None or item["event"].is_set():
                return False
            item["approved"] = bool(approved)
            item["event"].set()
            return True
