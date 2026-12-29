"""Small synchronous NOVA-to-MCP bridge for the private Presentation Studio runtime.

The upstream Chuk engine runs in a dedicated, plugin-owned Python process. NOVA's
core Python environment never imports chuk-mcp-pptx or its dependencies.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


class MCPBridgeError(RuntimeError):
    """Raised when the private MCP server cannot start or complete a tool call."""


class MCPBridge:
    def __init__(self, plugin_dir: Path, config: dict[str, Any], logger: logging.Logger) -> None:
        self.plugin_dir = Path(plugin_dir).resolve()
        self.config = dict(config or {})
        self.logger = logger
        self.runtime_dir = self.plugin_dir / "runtime"
        self.engine_dir = self.plugin_dir / "engine"
        self.worker = self.plugin_dir / "worker" / "driver.py"
        self.data_dir = (self.plugin_dir / str(self.config.get("data_dir", "data"))).resolve()
        self.output_dir = self.data_dir / "output"
        self._process: subprocess.Popen[str] | None = None
        self._responses: queue.Queue[dict[str, Any] | BaseException] = queue.Queue()
        self._lock = threading.RLock()
        self._next_id = 1
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._tools: list[dict[str, Any]] = []

    def start(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return list(self._tools)
            python = self.runtime_dir / "python.exe"
            if os.name != "nt":
                python = self.runtime_dir / "bin" / "python"
            if not python.is_file():
                raise MCPBridgeError(
                    "The private Python runtime is missing. Reinstall NOVA Presentation Studio "
                    "from its complete Windows plugin ZIP; do not install dependencies into NOVA's core Python."
                )
            if not self.worker.is_file() or not self.engine_dir.is_dir():
                raise MCPBridgeError("The bundled Chuk engine or MCP worker files are incomplete.")

            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.output_dir.mkdir(parents=True, exist_ok=True)
            artifacts = self.data_dir / "artifacts"
            artifacts.mkdir(parents=True, exist_ok=True)

            env = os.environ.copy()
            env.update({
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "MCP_STDIO": "1",
                "CHUK_ARTIFACTS_PROVIDER": "filesystem",
                "CHUK_ARTIFACTS_PATH": str(artifacts),
                "NOVA_PRESENTATION_PLUGIN_DIR": str(self.plugin_dir),
                "NOVA_PRESENTATION_DATA_DIR": str(self.data_dir),
            })
            command = [
                str(python),
                str(self.worker),
                "--engine-host",
                str(self.plugin_dir / "worker" / "engine_host.py"),
                "--data-dir",
                str(self.data_dir),
                "--start-timeout",
                str(int(self.config.get("mcp_start_timeout_seconds", 90))),
            ]
            self._process = subprocess.Popen(
                command,
                cwd=str(self.data_dir),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._responses = queue.Queue()
            self._reader = threading.Thread(target=self._read_stdout, name="NOVA-Presentation-MCP", daemon=True)
            self._stderr_reader = threading.Thread(target=self._read_stderr, name="NOVA-Presentation-MCP-log", daemon=True)
            self._reader.start()
            self._stderr_reader.start()

            ready = self._receive(timeout=float(self.config.get("mcp_start_timeout_seconds", 90)))
            if not ready.get("ready"):
                self.shutdown()
                raise MCPBridgeError(str(ready.get("error", "MCP engine startup did not complete.")))
            self._tools = [item for item in ready.get("tools", []) if isinstance(item, dict) and item.get("name")]
            if not self._tools:
                self.shutdown()
                raise MCPBridgeError("The Chuk MCP engine started but did not publish any tools.")
            self.logger.info("NOVA Presentation Studio connected to Chuk MCP with %d tools.", len(self._tools))
            return list(self._tools)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                self.start()
            response = self._request("call_tool", name=name, arguments=dict(arguments or {}))
            if not response.get("ok", False):
                raise MCPBridgeError(str(response.get("error", f"Chuk tool {name} failed.")))
            result = response.get("result")
            if not isinstance(result, dict):
                return result
            if result.get("is_error"):
                message = " ".join(str(item) for item in result.get("text", []) if item)
                raise MCPBridgeError(message or f"Chuk tool {name} reported an error.")
            structured = result.get("structured_content")
            if structured is not None:
                return structured
            texts = result.get("text", [])
            if len(texts) == 1:
                raw = str(texts[0])
                try:
                    return json.loads(raw)
                except (TypeError, ValueError):
                    return {"message": raw}
            return {"content": [str(item) for item in texts]}

    def status(self) -> dict[str, Any]:
        process = self._process
        return {
            "engine": "IBM-Labs/chuk-mcp-pptx",
            "engine_version": "0.4.1",
            "transport": "stdio",
            "runtime": str(self.runtime_dir),
            "data_dir": str(self.data_dir),
            "output_dir": str(self.output_dir),
            "process_running": bool(process is not None and process.poll() is None),
            "process_id": process.pid if process is not None and process.poll() is None else None,
            "tool_count": len(self._tools),
            "tool_names": [item.get("name") for item in self._tools],
        }

    def shutdown(self) -> None:
        with self._lock:
            process = self._process
            if process is None:
                return
            try:
                if process.poll() is None and process.stdin is not None:
                    request_id = self._next_id
                    self._next_id += 1
                    process.stdin.write(json.dumps({"id": request_id, "method": "shutdown"}) + "\n")
                    process.stdin.flush()
                    try:
                        self._receive(timeout=5)
                    except Exception:
                        pass
                process.wait(timeout=5)
            except Exception:
                try:
                    process.terminate()
                    process.wait(timeout=3)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
            finally:
                self._process = None
                self._tools = []

    def _request(self, method: str, **payload: Any) -> dict[str, Any]:
        process = self._process
        if process is None or process.poll() is not None or process.stdin is None:
            raise MCPBridgeError("The private Chuk MCP process is not running.")
        request_id = self._next_id
        self._next_id += 1
        message = {"id": request_id, "method": method, **payload}
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise MCPBridgeError(f"Could not send request to Chuk MCP: {exc}") from exc
        return self._receive(timeout=float(self.config.get("mcp_call_timeout_seconds", 180)))

    def _receive(self, timeout: float) -> dict[str, Any]:
        try:
            item = self._responses.get(timeout=timeout)
        except queue.Empty as exc:
            raise MCPBridgeError(f"Chuk MCP request timed out after {timeout:g} seconds.") from exc
        if isinstance(item, BaseException):
            raise MCPBridgeError(f"Could not read Chuk MCP response: {item}") from item
        return item

    def _read_stdout(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            return
        try:
            for line in process.stdout:
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        self._responses.put(item)
                except ValueError:
                    self.logger.warning("Ignoring non-JSON output from Presentation Studio worker: %s", line[:500])
        except Exception as exc:
            self._responses.put(exc)

    def _read_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            for line in process.stderr:
                self.logger.info("[Presentation Studio] %s", line.rstrip())
        except Exception:
            self.logger.debug("Presentation Studio stderr stream ended.", exc_info=True)
