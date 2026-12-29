"""In-process event dispatcher for lifecycle and observability hooks."""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Callable

EventHandler = Callable[[dict[str, Any]], None]


class EventBus:
    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self.logger = logger or logging.getLogger(__name__)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._subscribers[event_name].append(handler)

    def publish(self, event_name: str, payload: dict[str, Any] | None = None) -> None:
        event = dict(payload or {})
        for handler in tuple(self._subscribers.get(event_name, ())):
            try:
                handler(event)
            except Exception:
                self.logger.exception("Event handler failed for %s", event_name)
