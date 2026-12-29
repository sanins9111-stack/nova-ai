"""Default-deny capability checks with optional per-operation confirmation."""
from __future__ import annotations

import logging
from typing import Callable, Mapping, Any

from core.exceptions import PermissionDenied

ConfirmationHandler = Callable[[str, str, str], bool]


class PermissionManager:
    def __init__(
        self,
        policy: Mapping[str, Any],
        confirmation_handler: ConfirmationHandler | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.policy = dict(policy.get("capabilities", {}))
        self.confirmation_handler = confirmation_handler
        self.logger = logger or logging.getLogger(__name__)

    def authorize(self, tool_id: str, permissions: tuple[str, ...] | list[str]) -> None:
        for permission in permissions:
            rule = self.policy.get(permission, {})
            if not isinstance(rule, dict) or not bool(rule.get("allowed", False)):
                self.logger.warning("Denied %s for %s: capability is not granted by policy", permission, tool_id)
                raise PermissionDenied(f"Permission '{permission}' is disabled in configs/permissions.yaml")
            if bool(rule.get("require_confirmation", False)):
                reason = str(rule.get("reason", "This operation may affect local resources."))
                if self.confirmation_handler is None or not self.confirmation_handler(tool_id, permission, reason):
                    self.logger.warning("Denied %s for %s: user confirmation missing", permission, tool_id)
                    raise PermissionDenied(f"User did not approve '{permission}' for tool '{tool_id}'")
        self.logger.info("Authorized tool %s with permissions %s", tool_id, list(permissions))
