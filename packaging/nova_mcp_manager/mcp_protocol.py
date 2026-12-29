"""MCP JSON-RPC clients for modern and legacy STDIO / Streamable HTTP servers.

Uses Python's standard library so NOVA's frozen host runtime needs no MCP SDK.
Implements modern 2026-07-28 request metadata and probes older servers before
falling back to the 2025 initialize handshake.
"""
from __future__ import annotations

import base64
import base64
import json
import logging
import queue
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


CURRENT_PROTOCOL = "2026-07-28"
LEGACY_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


class MCPProtocolError(RuntimeError):
    """Raised for invalid JSON-RPC / MCP responses."""


class MCPTimeoutError(TimeoutError):
    """Raised when an MCP server does not answer within its configured timeout."""


class MCPTransportError(MCPProtocolError):
    """Raised when the underlying process or network transport is no longer usable."""


def _meta(protocol: str) -> dict[str, Any]:
    return {
        "io.modelcontextprotocol/protocolVersion": protocol,
        "io.modelcontextprotocol/clientInfo": {"name": "NOVA MCP Manager", "version": "1.0.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _parse_sse(payload: bytes) -> list[dict[str, Any]]:
    """Read request-scoped SSE events and return JSON-RPC message objects."""
    text = payload.decode("utf-8", errors="replace")
    messages: list[dict[str, Any]] = []
    data_lines: list[str] = []
    for line in text.splitlines() + [""]:
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif not line and data_lines:
            raw = "\n".join(data_lines)
            data_lines.clear()
            if raw and raw != "[DONE]":
                try:
                    value = json.loads(raw)
                    if isinstance(value, dict):
                        messages.append(value)
                except ValueError as exc:
                    raise MCPProtocolError("Streamable HTTP returned an invalid SSE data event.") from exc
    return messages


class MCPClient(ABC):
    def __init__(self, *, timeout: float = 30.0, logger: logging.Logger | None = None) -> None:
        self.timeout = max(1.0, float(timeout))
        self.log = logger or logging.getLogger("nova.mcp")
        self.protocol_version = ""
        self.server_info: dict[str, Any] = {}
        self.tools: list[dict[str, Any]] = []
        self.connected = False
        self._request_id = 0
        self._request_extra_headers: dict[str, str] = {}
        self._lock = threading.RLock()

    @abstractmethod
    def _send_request(self, message: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def _send_notification(self, message: dict[str, Any]) -> None:
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        raise NotImplementedError

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def rpc(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        with self._lock:
            message = {"jsonrpc": "2.0", "id": self._next_id(), "method": method}
            if params is not None:
                message["params"] = params
            response = self._send_request(message, timeout=timeout)
            if not isinstance(response, dict):
                raise MCPProtocolError("MCP server returned a non-object JSON-RPC response.")
            if response.get("error"):
                err = response["error"]
                raise MCPProtocolError(
                    "MCP " + method + " failed: " + str(err.get("message", err))
                )
            result = response.get("result")
            if not isinstance(result, dict):
                raise MCPProtocolError("MCP " + method + " response did not contain an object result.")
            if self.protocol_version == CURRENT_PROTOCOL:
                result_type = result.get("resultType")
                if result_type == "input_required":
                    raise MCPProtocolError("MCP server requested extra round-trip input; MRTR is not yet supported.")
                if result_type != "complete":
                    raise MCPProtocolError("Modern MCP response is missing resultType='complete'.")
            return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send_notification(message)

    def connect(self) -> dict[str, Any]:
        """Probe modern MCP first; only non-modern errors trigger legacy initialize."""
        with self._lock:
            self.protocol_version = CURRENT_PROTOCOL
            request = {
                "jsonrpc": "2.0", "id": self._next_id(), "method": "server/discover",
                "params": {"_meta": _meta(CURRENT_PROTOCOL)},
            }
            try:
                response = self._send_request(request, timeout=min(self.timeout, 5.0))
            except Exception as exc:
                self.log.info("Modern MCP discovery unavailable; trying legacy handshake: %s", exc)
                response = None

            modern = False
            if isinstance(response, dict) and isinstance(response.get("error"), dict):
                error = response["error"]
                if int(error.get("code", 0)) == -32022:
                    supported = (error.get("data") or {}).get("supported", [])
                    if not isinstance(supported, list) or CURRENT_PROTOCOL not in supported:
                        raise MCPProtocolError(
                            "MCP server does not support a protocol version implemented by this client. "
                            + "Server supports: " + ", ".join(str(item) for item in supported)
                        )
                    response = self._send_request(request, timeout=self.timeout)
                    if not isinstance(response, dict) or response.get("error"):
                        raise MCPProtocolError("MCP server discovery retry failed: " + str(response.get("error") if isinstance(response, dict) else response))
                else:
                    # Unknown-method/other error means the peer is legacy; do not treat a recognized
                    # modern UnsupportedProtocolVersionError as a legacy server.
                    response = None

            if isinstance(response, dict) and isinstance(response.get("result"), dict):
                result = response["result"]
                versions = result.get("supportedVersions") or result.get("supported_versions") or []
                if not isinstance(versions, list) or CURRENT_PROTOCOL not in versions:
                    raise MCPProtocolError(
                        "MCP server discovery did not advertise a supported version for NOVA. "
                        + "Advertised versions: " + ", ".join(str(item) for item in (versions if isinstance(versions, list) else []))
                    )
                result_type = result.get("resultType")
                if result_type != "complete":
                    raise MCPProtocolError("Modern MCP discovery response is missing resultType=complete.")
                meta = result.get("_meta") if isinstance(result.get("_meta"), dict) else {}
                self.protocol_version = CURRENT_PROTOCOL
                self.server_info = meta.get("io.modelcontextprotocol/serverInfo") or result.get("serverInfo") or result.get("server_info") or {}
                modern = True

            if not modern:
                self.protocol_version = ""
                last_error: Exception | None = None
                initialized = False
                for version in LEGACY_PROTOCOLS:
                    try:
                        result = self.rpc("initialize", {
                            "protocolVersion": version,
                            "capabilities": {},
                            "clientInfo": {"name": "NOVA MCP Manager", "version": "1.0.0"},
                        }, timeout=self.timeout)
                        self.protocol_version = str(result.get("protocolVersion") or version)
                        self.server_info = result.get("serverInfo") or {}
                        self.notify("notifications/initialized")
                        initialized = True
                        break
                    except (MCPTimeoutError, MCPTransportError):
                        # A silent/dead transport cannot be repaired by trying another protocol version.
                        raise
                    except Exception as exc:
                        last_error = exc
                if not initialized:
                    raise MCPProtocolError("MCP initialization failed: " + str(last_error or "unknown error"))

            self.tools = self._list_all_tools()
            self.connected = True
            return {"protocol_version": self.protocol_version, "server_info": self.server_info, "tools": self.tools}
    def _list_all_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(100):
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            if self.protocol_version == CURRENT_PROTOCOL:
                params["_meta"] = _meta(self.protocol_version)
            result = self.rpc("tools/list", params)
            page = result.get("tools", [])
            if not isinstance(page, list):
                raise MCPProtocolError("MCP tools/list returned an invalid tools collection.")
            tools.extend(item for item in page if isinstance(item, dict) and isinstance(item.get("name"), str))
            cursor = result.get("nextCursor") or result.get("next_cursor")
            if not cursor:
                return tools
        raise MCPProtocolError("MCP tools/list exceeded the 100-page safety limit.")

    def call_tool(self, name: str, arguments: dict[str, Any], input_schema: dict[str, Any] | None = None) -> Any:
        params: dict[str, Any] = {"name": name, "arguments": dict(arguments or {})}
        if self.protocol_version == CURRENT_PROTOCOL:
            params["_meta"] = _meta(self.protocol_version)
        with self._lock:
            self._request_extra_headers = self._headers_for_tool(name, arguments or {}, input_schema or {})
            try:
                result = self.rpc("tools/call", params, timeout=self.timeout)
            finally:
                self._request_extra_headers = {}
        if result.get("isError") or result.get("is_error"):
            content = result.get("content") or []
            message = " ".join(
                str(item.get("text", "")) if isinstance(item, dict) else str(item)
                for item in content
            )
            raise MCPProtocolError(message or "The MCP tool reported an error.")
        return result

    def _headers_for_tool(self, name: str, arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, str]:
        return {}

    def health_check(self) -> dict[str, Any]:
        """Probe a live server using a method valid in both current and legacy MCP."""
        if self.protocol_version == CURRENT_PROTOCOL:
            params = {"_meta": _meta(self.protocol_version)}
            result = self.rpc("tools/list", params, timeout=min(self.timeout, 10.0))
            tools = result.get("tools", [])
            if not isinstance(tools, list):
                raise MCPProtocolError("MCP health check received invalid tools/list output.")
            return {"ok": True, "tool_count": len(tools)}
        return self.rpc("ping", {}, timeout=min(self.timeout, 10.0))


class StdioMCPClient(MCPClient):
    """MCP stdio client: newline-delimited JSON-RPC over a child process."""

    def __init__(
        self,
        command: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout: float = 30.0,
        logger: logging.Logger | None = None,
        log_callback=None,
        creationflags: int = 0,
    ) -> None:
        super().__init__(timeout=timeout, logger=logger)
        self.command = list(command)
        self.cwd = cwd
        self.env = dict(env or {})
        self.log_callback = log_callback
        self.creationflags = creationflags
        self.process: subprocess.Popen[str] | None = None
        self._responses: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._pending_lock = threading.Lock()
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

    def start_process(self) -> None:
        if self.process is not None and self.process.poll() is None:
            return
        self.process = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=False,
            creationflags=self.creationflags,
        )
        self._stdout_thread = threading.Thread(target=self._read_stdout, name="NOVA-MCP-stdout", daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, name="NOVA-MCP-stderr", daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    @property
    def running(self) -> bool:
        return bool(self.process is not None and self.process.poll() is None)

    def _emit_log(self, line: str) -> None:
        value = line.rstrip("\r\n")[:1000]
        if self.log_callback:
            self.log_callback(value)
        else:
            self.log.info("[MCP STDIO] %s", value)

    def _read_stdout(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            return
        try:
            for line in process.stdout:
                try:
                    message = json.loads(line)
                    if not isinstance(message, dict):
                        raise ValueError("JSON-RPC message is not an object")
                except ValueError:
                    # MCP requires stdout to contain only JSON-RPC messages.
                    self._emit_log("Protocol warning: ignored non-JSON stdout line: " + line[:240])
                    continue
                request_id = message.get("id")
                response_key = None
                if isinstance(request_id, int) and not isinstance(request_id, bool):
                    response_key = request_id
                elif isinstance(request_id, str) and request_id.isdecimal():
                    response_key = int(request_id)
                if response_key is not None:
                    with self._pending_lock:
                        target = self._responses.get(response_key)
                    if target is not None:
                        target.put(message)
                    else:
                        self._emit_log("Ignored response for unknown request id: " + str(request_id))
                elif message.get("method"):
                    self._emit_log("Server notification: " + str(message.get("method")))
                else:
                    self._emit_log("Ignored JSON-RPC response with unsupported id: " + str(request_id))
        except Exception as exc:
            self._emit_log("STDIO reader stopped: " + str(exc))
        finally:
            with self._pending_lock:
                pending = list(self._responses.values())
            for target in pending:
                target.put({"_transport_error": "MCP server stdout closed."})

    def _read_stderr(self) -> None:
        process = self.process
        if process is None or process.stderr is None:
            return
        try:
            for line in process.stderr:
                self._emit_log(line)
        except Exception:
            pass

    def _send_request(self, message: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        self.start_process()
        process = self.process
        if process is None or process.stdin is None or not self.running:
            raise MCPTransportError("MCP stdio process is not running.")
        request_id = int(message["id"])
        target: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._pending_lock:
            self._responses[request_id] = target
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            process.stdin.flush()
            self._emit_log(
                "Sent JSON-RPC " + str(message.get("method")) + " id=" + str(request_id)
                + " pid=" + str(process.pid)
            )
        except (BrokenPipeError, OSError) as exc:
            raise MCPTransportError("Could not write to MCP server stdin: " + str(exc)) from exc
        try:
            try:
                response = target.get(timeout=timeout or self.timeout)
            except queue.Empty as exc:
                exit_code = process.poll()
                self._emit_log(
                    "Timed out waiting for " + str(message.get("method"))
                    + " id=" + str(request_id) + " process_exit_code=" + str(exit_code)
                )
                raise MCPTimeoutError(
                    "MCP server request " + str(message.get("method"))
                    + " timed out after " + str(timeout or self.timeout)
                    + " seconds (process exit code: " + str(exit_code) + ")."
                ) from exc
            if response.get("_transport_error"):
                raise MCPTransportError(str(response["_transport_error"]))
            return response
        finally:
            with self._pending_lock:
                self._responses.pop(request_id, None)

    def _send_notification(self, message: dict[str, Any]) -> None:
        self.start_process()
        process = self.process
        if process is None or process.stdin is None or not self.running:
            raise MCPProtocolError("MCP stdio process is not running.")
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise MCPTransportError("Could not write MCP notification: " + str(exc)) from exc

    def close(self) -> None:
        process = self.process
        self.connected = False
        if process is None:
            return
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            process.wait(timeout=4)
        except Exception:
            try:
                process.terminate()
                process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                    process.wait(timeout=2)
                except Exception:
                    pass
        # Always close the parent's pipe handles, even if the child already exited.
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                if stream is not None and not stream.closed:
                    stream.close()
            except Exception:
                pass
        for reader in (self._stdout_thread, self._stderr_thread):
            if reader is not None and reader.is_alive():
                reader.join(timeout=0.5)
        self.process = None
        self.tools = []


class StreamableHTTPMCPClient(MCPClient):
    """MCP Streamable HTTP client with 2026 stateless and 2025 session compatibility."""

    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(timeout=timeout, logger=logger)
        self.url = url
        self.headers = dict(headers or {})
        self.session_id: str | None = None
        self._legacy = False

    @staticmethod
    def _header_safe(value: str) -> str:
        if any(ord(ch) < 32 or ord(ch) > 126 for ch in value):
            raise MCPProtocolError("Configured HTTP header values must be visible ASCII; use an environment reference.")
        return value

    @staticmethod
    def _encode_mcp_value(value: str) -> str:
        raw = str(value)
        unsafe = (
            any(ord(ch) < 32 or ord(ch) > 126 for ch in raw)
            or raw != raw.strip()
            or (raw.startswith("=?base64?") and raw.endswith("?="))
        )
        if unsafe:
            return "=?base64?" + base64.b64encode(raw.encode("utf-8")).decode("ascii") + "?="
        return raw

    @staticmethod
    def validate_tool_schema(schema: Any) -> tuple[bool, str | None]:
        if not isinstance(schema, dict):
            return True, None
        headers: set[str] = set()

        def contains_annotation(value: Any) -> bool:
            if isinstance(value, dict):
                if "x-mcp-header" in value:
                    return True
                return any(contains_annotation(child) for child in value.values())
            if isinstance(value, list):
                return any(contains_annotation(child) for child in value)
            return False

        def walk(node: dict[str, Any], path: tuple[str, ...]) -> str | None:
            annotation = node.get("x-mcp-header")
            if annotation is not None:
                if not path:
                    return "x-mcp-header is not attached to an input property."
                if node.get("type") not in {"string", "integer", "boolean"}:
                    return "x-mcp-header only supports string, integer and boolean properties."
                if not isinstance(annotation, str) or not re.fullmatch(r"[!#$%&'*+.^_|~0-9A-Za-z-]{1,128}", annotation):
                    return "x-mcp-header contains an invalid HTTP header token."
                lowered = annotation.lower()
                if lowered in headers:
                    return "x-mcp-header values must be unique."
                headers.add(lowered)
            properties = node.get("properties", {})
            if isinstance(properties, dict):
                for key, child in properties.items():
                    if isinstance(child, dict):
                        error = walk(child, path + (str(key),))
                        if error:
                            return error
            for key, value in node.items():
                if key != "properties" and key != "x-mcp-header" and contains_annotation(value):
                    return "x-mcp-header is only valid on properties reachable through nested properties."
            return None

        error = walk(schema, ())
        return (False, error) if error else (True, None)

    def _headers_for_tool(self, name: str, arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, str]:
        if self.protocol_version != CURRENT_PROTOCOL:
            return {}
        valid, reason = self.validate_tool_schema(schema)
        if not valid:
            raise MCPProtocolError("Invalid x-mcp-header schema for " + name + ": " + str(reason))
        output: dict[str, str] = {}

        def walk(node: dict[str, Any], value: Any) -> None:
            properties = node.get("properties", {})
            if not isinstance(properties, dict) or not isinstance(value, dict):
                return
            for key, child in properties.items():
                if not isinstance(child, dict) or key not in value:
                    continue
                raw = value[key]
                header_name = child.get("x-mcp-header")
                if header_name:
                    if isinstance(raw, bool):
                        encoded = "true" if raw else "false"
                    elif isinstance(raw, int):
                        if abs(raw) > (2**53 - 1):
                            raise MCPProtocolError("x-mcp-header integer is outside the safe JavaScript range.")
                        encoded = str(raw)
                    elif isinstance(raw, str):
                        encoded = raw
                    else:
                        raise MCPProtocolError("x-mcp-header parameters must be string, integer or boolean values.")
                    output["Mcp-Param-" + str(header_name)] = self._encode_mcp_value(encoded)
                if isinstance(raw, dict):
                    walk(child, raw)

        walk(schema, arguments)
        return output

    def _http(self, message: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        method = str(message.get("method") or "")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        protocol = self.protocol_version or (CURRENT_PROTOCOL if method == "server/discover" else LEGACY_PROTOCOLS[1])
        modern = protocol == CURRENT_PROTOCOL
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        for key, value in self.headers.items():
            headers[key] = self._header_safe(str(value))
        if modern:
            headers.update({
                "MCP-Protocol-Version": CURRENT_PROTOCOL,
                "Mcp-Method": method,
            })
            if method == "tools/call" and params.get("name") is not None:
                headers["Mcp-Name"] = self._encode_mcp_value(str(params["name"]))
        elif method != "initialize":
            headers["MCP-Protocol-Version"] = protocol
            if self.session_id:
                headers["MCP-Session-Id"] = self.session_id
        for key, value in self._request_extra_headers.items():
            headers[key] = value
        body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
                content_type = response.headers.get("Content-Type", "").lower()
                assigned_session = response.headers.get("MCP-Session-Id") or response.headers.get("Mcp-Session-Id")
                if assigned_session:
                    self.session_id = assigned_session
                if not raw:
                    return {"_http_status": response.status}
                if "text/event-stream" in content_type:
                    events = _parse_sse(raw)
                    for item in reversed(events):
                        if item.get("id") == message.get("id"):
                            return item
                    if events:
                        return events[-1]
                    raise MCPProtocolError("MCP server returned an empty SSE stream.")
                try:
                    result = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    raise MCPProtocolError("MCP HTTP server returned an invalid JSON body.") from exc
                if not isinstance(result, dict):
                    raise MCPProtocolError("MCP HTTP response must be a JSON object.")
                return result
        except urllib.error.HTTPError as exc:
            raw = exc.read(4096)
            try:
                detail = json.loads(raw.decode("utf-8"))
            except Exception:
                detail = {}
            if exc.code == 404 and self.session_id:
                self.session_id = None
            if isinstance(detail, dict) and detail.get("error"):
                return detail
            raise MCPTransportError("MCP HTTP request returned HTTP " + str(exc.code) + ".") from exc
        except TimeoutError as exc:
            raise MCPTimeoutError("MCP HTTP request timed out.") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise MCPTransportError("MCP HTTP connection failed: " + str(exc)) from exc

    def _send_request(self, message: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        return self._http(message, timeout=timeout)

    def _send_notification(self, message: dict[str, Any]) -> None:
        # Legacy 2025 Streamable HTTP servers expect the initialized notification.
        if self.protocol_version == CURRENT_PROTOCOL:
            return
        response = self._http(message)
        status = int(response.get("_http_status", 202))
        if status not in (200, 202, 204):
            raise MCPProtocolError("MCP HTTP server rejected the initialized notification.")

    def close(self) -> None:
        self.connected = False
        if self.session_id:
            try:
                close_headers = dict(self.headers)
                close_headers["MCP-Session-Id"] = self.session_id
                if self.protocol_version and self.protocol_version != CURRENT_PROTOCOL:
                    close_headers["MCP-Protocol-Version"] = self.protocol_version
                request = urllib.request.Request(
                    self.url,
                    data=b"",
                    headers=close_headers,
                    method="DELETE",
                )
                with urllib.request.urlopen(request, timeout=min(self.timeout, 3.0)):
                    pass
            except Exception:
                pass
        self.session_id = None
        self.tools = []
