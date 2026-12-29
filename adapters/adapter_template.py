"""Copy this template when wrapping a ready-made external project.

This file is a contract example only. Replace the methods in a dedicated adapter
package; do not add domain engines to NOVA core.
"""
from __future__ import annotations
from typing import Any, Mapping


class ExampleAdapter:
    adapter_id = "vendor.project"
    version = "0.1.0"

    def initialize(self, config: Mapping[str, Any]) -> None:
        raise NotImplementedError("Adapter template only")

    def healthcheck(self) -> bool:
        raise NotImplementedError("Adapter template only")

    def invoke(self, operation: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        raise NotImplementedError("Adapter template only")

    def close(self) -> None:
        raise NotImplementedError("Adapter template only")
