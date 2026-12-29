"""Model provider contract used by future LLM adapters."""
from __future__ import annotations
from typing import Protocol, Mapping, Sequence, Any


class ModelInterface(Protocol):
    def chat(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        *,
        options: Mapping[str, Any] | None = None,
        keep_alive: str | int = "2m",
        response_format: str | dict[str, Any] | None = None,
    ) -> str: ...

    def list_models(self) -> list[str]: ...
    def load_model(self, model: str, keep_alive: str | int = "2m") -> None: ...
    def unload_model(self, model: str) -> None: ...
