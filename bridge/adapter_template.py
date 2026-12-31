"""Reference adapter contract for NOVA Bridge integrations."""
from __future__ import annotations
from typing import Any, Mapping

class Adapter:
    adapter_id = "replace.with.unique.id"
    adapter_kind = "manual"

    def initialize(self, config: Mapping[str, Any]) -> None:
        self.config = dict(config)

    def healthcheck(self) -> bool:
        return False

    def invoke(self, operation: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        raise NotImplementedError("Implement and review an adapter before enabling execution.")

    def close(self) -> None:
        return None
