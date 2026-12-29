"""Routes local requests to the configured planner, coder, or approved tools."""
from __future__ import annotations

import logging
import re
from typing import Any

from core.event_bus import EventBus
from core.exceptions import ModelError
from core.executor import Executor
from core.planner import Planner
from core.task_manager import TaskManager
from core.tool_registry import ToolRegistry


class Router:
    CODING_PATTERNS = (
        r"\b(write|generate|create|implement|debug|fix|refactor|review|test)\b.{0,48}\b(code|script|function|class|component|app|program|api|sql)\b",
        r"\b(code|script|function|class|component|app|program|api|sql)\b.{0,48}\b(debug|fix|refactor|implement|write|generate|review|test)\b",
        r"\b(python|typescript|javascript|react|rust|tauri|html|css)\b.{0,48}\b(write|implement|debug|fix|refactor|generate|create|build|test)\b",
        r"\b(write|implement|debug|fix|refactor|generate|create|build|test)\b.{0,48}\b(python|typescript|javascript|react|rust|tauri|html|css)\b",
        r"```[\w+-]*\s*\n",
    )
    CODING_PHRASES_FA = (
        "کدنویسی", "برنامه‌نویسی", "برنامه نویسی", "کد بنویس", "کد تولید",
        "اصلاح کد", "بررسی کد", "دیباگ", "اشکال‌زدایی", "اشکال زدایی",
        "رفع خطای کد", "خطای برنامه", "پیاده‌سازی", "پیاده سازی",
        "تست بنویس", "توسعه پروژه", "کامپوننت ری‌اکت", "کد پایتون",
    )

    def __init__(
        self,
        planner: Planner,
        executor: Executor,
        tool_registry: ToolRegistry,
        *,
        task_manager: TaskManager | None = None,
        event_bus: EventBus | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.planner = planner
        self.executor = executor
        self.tool_registry = tool_registry
        self.task_manager = task_manager
        self.event_bus = event_bus or EventBus()
        self.logger = logger or logging.getLogger(__name__)

    def handle(self, request: str) -> str:
        if not request.strip():
            return "Please enter a request."
        if self.task_manager:
            return self.task_manager.run(self._handle, request)
        return self._handle(request)

    @classmethod
    def looks_like_coding_task(cls, request: str) -> bool:
        normalized = request.lower()
        if any(phrase in normalized for phrase in cls.CODING_PHRASES_FA):
            return True
        return any(re.search(pattern, normalized, re.IGNORECASE | re.DOTALL) for pattern in cls.CODING_PATTERNS)

    def _installed_models(self) -> set[str] | None:
        try:
            return set(self.planner.model_manager.client.list_models())
        except Exception as exc:
            self.logger.warning("Could not verify installed Ollama models before routing: %s", exc)
            # Do not mask the actual Ollama connection error; inference will report it.
            return None

    def _role_or_fallback(self, requested: str, installed: set[str] | None) -> tuple[str, str | None]:
        if installed is None:
            return requested, None
        roles = self.planner.model_manager.model_roles
        requested_model = roles.get(requested)
        if requested_model and requested_model in installed:
            return requested, None
        fallback = "executor" if requested == "planner" else "planner"
        fallback_model = roles.get(fallback)
        if fallback_model and fallback_model in installed:
            reason = f"Configured {requested} model '{requested_model}' is not installed; using {fallback} model '{fallback_model}'."
            self.logger.warning(reason)
            return fallback, reason
        raise ModelError(
            f"Neither configured model is installed. Missing {requested}: '{requested_model}', "
            f"{fallback}: '{fallback_model}'. Check `ollama list` and configs/models.yaml."
        )

    def _select_executor_tool(self, task: str) -> dict[str, Any] | None:
        selector = getattr(self.executor, "select_tool", None)
        if not callable(selector):
            return None
        try:
            selected = selector(task, self.tool_registry.describe_tools())
            if (
                not isinstance(selected, dict)
                or not isinstance(selected.get("tool_name"), str)
                or not isinstance(selected.get("tool_input"), dict)
            ):
                return None
            if selected["tool_name"] not in {item["id"] for item in self.tool_registry.describe_tools()}:
                return None
            return selected
        except Exception as exc:
            self.logger.warning("Executor tool selection failed; continuing with code generation: %s", exc)
            return None
    def _emit_meta(self, route: str, role: str, reason: str | None = None):
        model = self.planner.model_manager.model_roles.get(role)
        self.logger.info(
            "Router decision route=%s role=%s model=%s reason=%s",
            route, role, model, reason or "configured route",
        )
        event = {"type": "meta", "route": route, "role": role, "model": model}
        if reason:
            event["reason"] = reason
        return event

    def _stream_selected(self, role: str, request: str, task: str, installed: set[str] | None, cancel_event=None):
        """Stream a selected role; switch roles only before any partial output exists."""
        produced = False
        try:
            stream = self.planner.stream_answer(request, cancel_event) if role == "planner" else self.executor.stream_task(task, cancel_event)
            for token in stream:
                if cancel_event is not None and cancel_event.is_set():
                    break
                produced = True
                yield {"type": "token", "content": token}
            return role
        except Exception as exc:
            fallback_role = "planner" if role == "executor" else "executor"
            fallback_name = self.planner.model_manager.model_roles.get(fallback_role)
            if produced or installed is None or fallback_name not in installed:
                raise
            reason = (
                f"{role.title()} model failed before producing output ({exc}); "
                f"safely falling back to {fallback_role.title()} '{fallback_name}'."
            )
            self.logger.exception("Model role %s failed before first token; using %s fallback.", role, fallback_role)
            yield self._emit_meta("model_fallback", fallback_role, reason)
            fallback_stream = (
                self.planner.stream_answer(request, cancel_event)
                if fallback_role == "planner"
                else self.executor.stream_task(request, cancel_event)
            )
            for token in fallback_stream:
                if cancel_event is not None and cancel_event.is_set():
                    break
                yield {"type": "token", "content": token}
            return fallback_role

    def stream(self, request: str, *, model_mode="auto", cancel_event=None):
        """Route and stream tokens. A single ModelManager serializes model switching."""
        if not request.strip():
            yield {"type": "error", "message": "Please enter a request."}
            return
        if model_mode not in {"auto", "planner", "executor"}:
            yield {"type": "error", "message": "model_mode must be auto, planner or executor"}
            return

        self.event_bus.publish("task.started", {"request": request})
        try:
            installed = self._installed_models()
            reason = None

            if model_mode in {"planner", "executor"}:
                role, reason = self._role_or_fallback(model_mode, installed)
                route = "answer" if role == "planner" else "code"
                if role == "executor":
                    selected = self._select_executor_tool(request)
                    if selected:
                        route = "tool"
                        yield self._emit_meta(route, "planner", "Coder selected a registered MCP/NOVA tool.")
                        result = self.tool_registry.execute(selected["tool_name"], selected["tool_input"])
                        answer = self.planner.finalize(request, str(result), f"tool:{selected['tool_name']}")
                        yield {"type": "token", "content": answer}
                        role = "planner"
                    else:
                        yield self._emit_meta(route, role, reason)
                        role = yield from self._stream_selected(role, request, request, installed, cancel_event)
                else:
                    yield self._emit_meta(route, role, reason)
                    role = yield from self._stream_selected(role, request, request, installed, cancel_event)
            else:
                planner_role, planner_fallback = self._role_or_fallback("planner", installed)
                if planner_role == "executor":
                    route = "code"
                    role = "executor"
                    reason = planner_fallback or "Planner unavailable; used installed Executor model."
                    yield self._emit_meta(route, role, reason)
                    role = yield from self._stream_selected(role, request, request, installed, cancel_event)
                else:
                    try:
                        plan = self.planner.create_plan(request, self.tool_registry.describe_tools())
                    except Exception as planner_error:
                        executor_name = self.planner.model_manager.model_roles.get("executor")
                        if installed is None or executor_name not in installed:
                            raise
                        route = "planner_fallback"
                        role = "executor"
                        reason = f"Planner failed before routing ({planner_error}); using installed Executor '{executor_name}'."
                        yield self._emit_meta(route, role, reason)
                        role = yield from self._stream_selected(role, request, request, installed, cancel_event)
                        plan = None
                    if plan is not None:
                        route = plan.route
                    if plan is None:
                        pass
                    elif route == "answer" and self.looks_like_coding_task(request):
                        route = "code"
                        self.logger.info("Deterministic coding-intent rule upgraded planner answer route to code.")
                        reason = "Coding intent detected from request; routed to configured Executor."
                    if route == "code":
                        role, fallback_reason = self._role_or_fallback("executor", installed)
                        if role != "executor":
                            route = "code_fallback"
                            reason = fallback_reason
                            yield self._emit_meta(route, role, reason)
                            for token in self.planner.stream_answer(request, cancel_event):
                                if cancel_event is not None and cancel_event.is_set():
                                    break
                                yield {"type": "token", "content": token}
                        else:
                            selected = self._select_executor_tool(plan.task or request)
                            if selected:
                                route = "tool"
                                yield self._emit_meta(route, "planner", "Coder selected a registered MCP/NOVA tool.")
                                result = self.tool_registry.execute(selected["tool_name"], selected["tool_input"])
                                answer = self.planner.finalize(request, str(result), f"tool:{selected['tool_name']}")
                                yield {"type": "token", "content": answer}
                                role = "planner"
                            else:
                                yield self._emit_meta(route, role, reason)
                                role = yield from self._stream_selected(role, request, plan.task or request, installed, cancel_event)
                    elif route == "answer":
                        role = "planner"
                        yield self._emit_meta(route, role)
                        role = yield from self._stream_selected(role, request, request, installed, cancel_event)
                    elif route == "tool":
                        role, fallback_reason = self._role_or_fallback("planner", installed)
                        if role != "planner":
                            raise ModelError(fallback_reason or "Planner model is not available for tool-result synthesis.")
                        yield self._emit_meta(route, role)
                        result = self.tool_registry.execute(plan.tool_name, plan.tool_input or {})
                        answer = self.planner.finalize(request, str(result), f"tool:{plan.tool_name}")
                        yield {"type": "token", "content": answer}

            self.event_bus.publish("task.completed", {"request": request, "route": route})
            yield {"type": "done", "route": route, "role": role, "model": self.planner.model_manager.model_roles.get(role)}
        except Exception as exc:
            self.event_bus.publish("task.failed", {"request": request, "error": str(exc)})
            self.logger.exception("Streaming request failed")
            yield {"type": "error", "message": str(exc)}

    def _handle(self, request: str) -> str:
        self.event_bus.publish("task.started", {"request": request})
        try:
            plan = self.planner.create_plan(request, self.tool_registry.describe_tools())
            route = plan.route
            if route == "answer" and self.looks_like_coding_task(request):
                route = "code"
            if route == "answer":
                result = plan.final_answer or plan.task or "The planner did not provide a response. Please try again."
                final = result
            elif route == "code":
                installed = self._installed_models()
                role, reason = self._role_or_fallback("executor", installed)
                if role == "executor":
                    selected = self._select_executor_tool(plan.task or request)
                    if selected:
                        result_obj = self.tool_registry.execute(selected["tool_name"], selected["tool_input"])
                        final = self.planner.finalize(request, str(result_obj), f"tool:{selected['tool_name']}")
                        route = "tool"
                    else:
                        try:
                            result = self.executor.execute_task(plan.task or request)
                            final = self.planner.finalize(request, result, "executor")
                        except Exception as exc:
                            if installed is not None and self.planner.model_manager.model_roles.get("planner") not in installed:
                                raise
                            self.logger.exception("Executor failed during non-streaming request; trying Planner fallback.")
                            final = "".join(self.planner.stream_answer(request)).strip()
                else:
                    final = "".join(self.planner.stream_answer(request)).strip()
            elif route == "tool":
                result_obj: Any = self.tool_registry.execute(plan.tool_name, plan.tool_input or {})
                final = self.planner.finalize(request, str(result_obj), f"tool:{plan.tool_name}")
            else:
                final = plan.final_answer or "Unable to route this request."
            self.event_bus.publish("task.completed", {"request": request, "route": route})
            return final
        except Exception as exc:
            self.event_bus.publish("task.failed", {"request": request, "error": str(exc)})
            raise
