"""Serializes model access and keeps only one configured role model active."""
from __future__ import annotations

import logging
import subprocess
import threading
from typing import Any, Mapping, Sequence

from core.exceptions import ModelError, OllamaError
from core.ollama_client import OllamaClient


class ModelManager:
    def __init__(
        self,
        client: OllamaClient,
        model_roles: Mapping[str, str],
        keep_alive: str | int = "2m",
        unload_on_shutdown: bool = True,
        options: Mapping[str, Any] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.client = client
        self.model_roles = dict(model_roles)
        self.keep_alive = keep_alive
        self.unload_on_shutdown = unload_on_shutdown
        self.options = dict(options or {})
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.RLock()
        self._active_model: str | None = None

    @property
    def active_model(self) -> str | None:
        return self._active_model

    def _check_resource_budget(self, model: str) -> None:
        size_reader = getattr(self.client, "get_model_size", None)
        if not callable(size_reader):
            return
        try:
            model_size = size_reader(model)
        except Exception as exc:
            self.logger.warning("Could not read model size for %s; resource preflight skipped: %s", model, exc)
            return
        if not isinstance(model_size, (int, float)) or model_size <= 0:
            return

        try:
            import psutil
            available_ram = int(psutil.virtual_memory().available)
        except Exception:
            self.logger.warning("RAM availability is unknown; model resource preflight skipped.")
            return

        available_vram = 0
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            output = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=1.5, check=True, creationflags=flags,
            ).stdout.strip().splitlines()
            available_vram = sum(int(line.strip()) for line in output if line.strip()) * 1024 * 1024
        except (OSError, subprocess.SubprocessError, ValueError):
            # CPU-only Ollama installations are supported.
            pass

        # The Ollama tag size is only a conservative proxy for runtime memory.
        # Keep 1.5 GiB for Windows/Ollama/desktop and add 15% for runtime overhead.
        reserve = int(1.5 * 1024 * 1024 * 1024)
        required = int(model_size * 1.15) + reserve
        available = available_ram + available_vram
        if available < required:
            # Do not manually move model tensors to disk. Ollama owns CPU/GPU
            # placement and Windows owns paging. A configured pagefile is a
            # last-resort capacity signal, not fast memory.
            try:
                swap_free = int(psutil.swap_memory().free)
            except Exception:
                swap_free = 0
            effective = available + swap_free
            if effective < required:
                available_gb = available / (1024 ** 3)
                swap_gb = swap_free / (1024 ** 3)
                required_gb = required / (1024 ** 3)
                raise ModelError(
                    f"Model '{model}' is estimated to need {required_gb:.1f} GiB including safety reserve, "
                    f"but only {available_gb:.1f} GiB RAM/VRAM and {swap_gb:.1f} GiB free pagefile are visible. "
                    "Close memory-heavy applications or choose a smaller Ollama model/context."
                )
            self.logger.warning(
                "RAM/VRAM preflight is short by %.2f GiB; %.2f GiB pagefile is free. "
                "Continuing and letting Ollama/Windows manage CPU offload and paging; SSD paging may be very slow.",
                (required - available) / (1024 ** 3), swap_free / (1024 ** 3),
            )
        self.logger.info(
            "Resource preflight passed for %s: model_size=%.2f GiB combined_available=%.2f GiB",
            model, model_size / (1024 ** 3), available / (1024 ** 3),
        )

    def load_model(self, role: str) -> None:
        """Explicitly preload one configured role model, unloading any other role first."""
        model = self.model_roles.get(role)
        if not model:
            raise ModelError(f"No model configured for role '{role}'")
        with self._lock:
            if self._active_model == model:
                return
            if self._active_model:
                self._unload_active()
            self._check_resource_budget(model)
            try:
                self.client.load_model(model, keep_alive=self.keep_alive)
            except OllamaError as exc:
                self._active_model = model
                raise ModelError(f"Could not load model '{model}': {exc}") from exc
            self._active_model = model
            self.logger.info("Loaded model for role %s: %s", role, model)

    def unload_model(self, role: str) -> None:
        """Unload the active model for a role; no-op if another role is active."""
        model = self.model_roles.get(role)
        if not model:
            raise ModelError(f"No model configured for role '{role}'")
        with self._lock:
            if self._active_model == model:
                self._unload_active()

    def chat(
        self,
        role: str,
        messages: Sequence[Mapping[str, str]],
        *,
        response_format: str | dict[str, Any] | None = None,
    ) -> str:
        model = self.model_roles.get(role)
        if not model:
            raise ModelError(f"No model configured for role '{role}'")
        with self._lock:
            if self._active_model != model:
                if self._active_model:
                    self._unload_active()
                self._check_resource_budget(model)
            try:
                result = self.client.chat(
                    model,
                    messages,
                    options=self.options,
                    keep_alive=self.keep_alive,
                    response_format=response_format,
                )
            except OllamaError:
                # The model may have been loaded before generation failed. Keep
                # tracking it so a later role switch still attempts to unload it.
                self._active_model = model
                raise
            self._active_model = model
            return result

    def chat_stream(self, role: str, messages, *, cancel_event=None):
        model = self.model_roles.get(role)
        if not model:
            raise ModelError(f"No model configured for role '{role}'")
        with self._lock:
            if self._active_model != model:
                if self._active_model:
                    self._unload_active()
                self._check_resource_budget(model)
            self._active_model = model
            self.logger.info("Streaming with role %s model %s", role, model)
            yield from self.client.chat_stream(
                model, messages, options=self.options, keep_alive=self.keep_alive,
                cancel_event=cancel_event,
            )

    def _unload_active(self) -> None:
        if not self._active_model:
            return
        previous = self._active_model
        try:
            self.client.unload_model(previous)
            self.logger.info("Unloaded model after role switch: %s", previous)
        except OllamaError as exc:
            # A failed unload must stop the switch: loading another large model
            # could exceed the available VRAM/RAM budget.
            raise ModelError(f"Could not unload '{previous}' before switching models: {exc}") from exc
        self._active_model = None

    def unload_all(self) -> None:
        with self._lock:
            self._unload_active()

    def shutdown(self) -> None:
        if self.unload_on_shutdown:
            try:
                self.unload_all()
            except ModelError:
                self.logger.exception("Failed to unload active model during shutdown")
