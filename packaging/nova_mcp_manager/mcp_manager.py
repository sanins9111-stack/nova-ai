"""Persistent multi-server MCP manager for NOVA."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
import uuid
import zipfile
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from interfaces.plugin_interface import PluginContext, ToolDefinition
from .mcp_protocol import MCPClient, MCPTimeoutError, MCPTransportError, StdioMCPClient, StreamableHTTPMCPClient

SERVER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,47}$")
ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
SECRET_RE = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|CREDENTIAL)", re.I)
TOOL_SLUG_RE = re.compile(r"[^A-Za-z0-9_.-]+")
CAPABILITIES = {"process.execute", "network.access", "filesystem.read", "filesystem.write", "user_data.access", "nova.tools"}


class MCPManagerError(RuntimeError):
    pass


def clean_schema(value: Any, root: bool = False) -> dict[str, Any]:
    """Preserve the complete JSON-compatible MCP inputSchema for Planner and Coder."""
    if not isinstance(value, dict):
        return {"type": "object"} if root else {}
    try:
        output = json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise MCPManagerError("MCP tool inputSchema is not JSON serializable.") from exc
    if root and "type" not in output:
        output["type"] = "object"
    return output

class MCPServerManager:
    def __init__(self, context: PluginContext, permission_policy: Mapping[str, Any] | None = None):
        self.context = context
        self.plugin_dir = Path(context.plugin_dir).resolve()
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        self.data_dir = local / "NOVA_AI" / "mcp_manager"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.sources_dir = self.data_dir / "sources"
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.runtimes_dir = self.data_dir / "runtimes"
        self.runtimes_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.data_dir / "servers.json"
        self.logger = context.logger
        self.register_tool = context.register_tool
        self.unregister_tool = context.unregister_tool or (lambda _tool_id: None)
        self.authorize = getattr(context, "authorize", None)
        self.permission_policy = permission_policy or getattr(context, "permission_policy", {}) or {}
        self.timeout = float(context.config.get("request_timeout_seconds", 30))
        self.base_python = self._find_base_python()
        self.lock = threading.RLock()
        self.records: dict[str, dict[str, Any]] = {}
        self.clients: dict[str, MCPClient] = {}
        self.tool_ids: dict[str, dict[str, str]] = {}
        self.logs: dict[str, deque[str]] = {}
        self._load_state()

    def _find_base_python(self) -> Path | None:
        configured = self.context.config.get("python_runtime")
        candidates = []
        if configured:
            candidates.append((self.plugin_dir / str(configured)).resolve())
        candidates += [self.plugin_dir / "runtimes" / "python" / "python.exe",
                       self.plugin_dir / "runtimes" / "python" / "bin" / "python"]
        return next((p for p in candidates if p.is_file()), None)

    def validate(self, value: Mapping[str, Any], allow_source: bool = False) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise MCPManagerError("Server configuration must be a JSON object.")
        cfg = dict(value)
        sid = str(cfg.get("id", "")).strip()
        if not SERVER_ID_RE.fullmatch(sid):
            raise MCPManagerError("Server id must be 2–48 letters, digits, dot, underscore or hyphen.")
        name = str(cfg.get("name") or sid).strip()
        if not name or len(name) > 120:
            raise MCPManagerError("Server name must be 1–120 characters.")
        transport = str(cfg.get("transport", "stdio")).lower().replace("_", "-")
        if transport in {"http", "streamablehttp"}:
            transport = "streamable-http"
        if transport not in {"stdio", "streamable-http"}:
            raise MCPManagerError("Transport must be stdio or streamable-http.")
        permissions = cfg.get("permissions", [])
        if not isinstance(permissions, list):
            raise MCPManagerError("permissions must be an array.")
        permission_set = {str(x) for x in permissions}
        if permission_set - CAPABILITIES:
            raise MCPManagerError("Unknown capabilities: " + ", ".join(sorted(permission_set - CAPABILITIES)))
        output = {"id": sid, "name": name, "description": str(cfg.get("description", ""))[:1000],
                  "transport": transport, "permissions": sorted(permission_set),
                  "enabled": bool(cfg.get("enabled", True)), "approved": bool(cfg.get("approved", False)),
                  "autostart": bool(cfg.get("autostart", False)),
                  "timeout_seconds": max(1.0, min(300.0, float(cfg.get("timeout_seconds", self.timeout))))}
        if transport == "stdio":
            command = str(cfg.get("command", "")).strip()
            args = cfg.get("args", [])
            if not command:
                raise MCPManagerError("STDIO servers require a command.")
            if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
                raise MCPManagerError("args must be an array of strings.")
            env = cfg.get("env", {})
            if not isinstance(env, dict):
                raise MCPManagerError("env must be an object.")
            clean_env = {}
            for key, raw in env.items():
                key = str(key)
                if not ENV_NAME_RE.fullmatch(key):
                    raise MCPManagerError("Invalid environment variable name: " + key)
                if isinstance(raw, dict) and set(raw) == {"env"}:
                    ref = str(raw["env"])
                    if not ENV_NAME_RE.fullmatch(ref):
                        raise MCPManagerError("Invalid environment variable reference.")
                    clean_env[key] = {"env": ref}
                elif isinstance(raw, str) and not SECRET_RE.search(key):
                    clean_env[key] = raw
                else:
                    raise MCPManagerError("Secrets must be references such as {env: API_TOKEN}; values are not stored.")
            runtime = str(cfg.get("runtime", "system")).lower()
            if runtime not in {"system", "python", "node"}:
                raise MCPManagerError("runtime must be system, python or node.")
            cwd = cfg.get("cwd")
            if cwd is not None and not isinstance(cwd, str):
                raise MCPManagerError("cwd must be a path string.")
            source_dir = cfg.get("source_dir")
            if source_dir is not None:
                if not allow_source or not isinstance(source_dir, str):
                    raise MCPManagerError("source_dir is only valid for imported projects.")
                source_dir = Path(source_dir).resolve()
                if not source_dir.is_relative_to(self.sources_dir.resolve()):
                    raise MCPManagerError("Imported source path is outside NOVA's MCP folder.")
            runtime_path = cfg.get("runtime_path")
            if runtime_path is not None and not isinstance(runtime_path, str):
                raise MCPManagerError("runtime_path must be a string.")
            output.update(command=command, args=list(args), env=clean_env, cwd=cwd,
                          runtime=runtime, runtime_path=runtime_path,
                          source_dir=str(source_dir) if source_dir else None)
        else:
            from urllib.parse import urlparse
            url = str(cfg.get("url", "")).strip()
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise MCPManagerError("Streamable HTTP requires an http:// or https:// URL.")
            if parsed.username or parsed.password:
                raise MCPManagerError("Do not embed credentials in URLs; use a secret environment reference in headers.")
            if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
                raise MCPManagerError("Remote Streamable HTTP servers must use HTTPS. Plain HTTP is allowed only on loopback.")
            headers = cfg.get("headers", {})
            if not isinstance(headers, dict):
                raise MCPManagerError("headers must be an object.")
            clean_headers = {}
            for key, raw in headers.items():
                key = str(key).strip()
                if not re.fullmatch(r"[!#$%&'*+.^_|~0-9A-Za-z-]{1,128}", key):
                    raise MCPManagerError("Invalid HTTP header name.")
                if isinstance(raw, dict) and set(raw) == {"env"}:
                    ref = str(raw["env"])
                    if not ENV_NAME_RE.fullmatch(ref):
                        raise MCPManagerError("Invalid header environment reference.")
                    clean_headers[key] = {"env": ref}
                elif isinstance(raw, str) and not SECRET_RE.search(key):
                    clean_headers[key] = raw
                else:
                    raise MCPManagerError("Sensitive HTTP headers must use {env: VARIABLE} references.")
            output.update(url=url, headers=clean_headers)
        return output

    def _load_state(self) -> None:
        try:
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
            servers = payload.get("servers", {}) if isinstance(payload, dict) else {}
            for sid, item in servers.items():
                try:
                    cfg = self.validate(item.get("config", {}), allow_source=True)
                    self.records[sid] = {"config": cfg, "status": "stopped", "error": None,
                                         "server_info": {}, "tools": [], "connected_at": None}
                    self.logs[sid] = deque(maxlen=200)
                except Exception as exc:
                    self.logger.warning("Ignoring invalid MCP config %s: %s", sid, exc)
        except (OSError, ValueError, TypeError):
            return

    def _save(self) -> None:
        payload = {"version": 1, "servers": {sid: {"config": rec["config"]} for sid, rec in self.records.items()}}
        temp = self.state_file.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.state_file)

    def _log(self, sid: str, message: str) -> None:
        self.logs.setdefault(sid, deque(maxlen=200)).append(time.strftime("%H:%M:%S") + " " + str(message)[:1000])

    def _resolve_env(self, values: Mapping[str, Any]) -> dict[str, str]:
        output = {}
        for key, raw in values.items():
            if isinstance(raw, dict) and set(raw) == {"env"}:
                name = str(raw["env"])
                value = os.environ.get(name)
                if value is None:
                    raise MCPManagerError("Required environment variable is not set: " + name)
                output[str(key)] = value
            elif isinstance(raw, str):
                output[str(key)] = raw
        return output

    def _required_permissions(self, cfg: Mapping[str, Any]) -> list[str]:
        required = set(cfg.get("permissions", []))
        required.add("process.execute" if cfg["transport"] == "stdio" else "network.access")
        return sorted(required)

    def _authorize(self, tool_id: str, permissions: list[str]) -> None:
        if permissions and not callable(self.authorize):
            raise MCPManagerError("NOVA permission service is unavailable; operation denied.")
        if permissions:
            self.authorize(tool_id, tuple(permissions))

    def _python_for(self, cfg: Mapping[str, Any]) -> Path:
        if cfg.get("runtime_path"):
            candidate = Path(cfg["runtime_path"]).expanduser().resolve()
        elif cfg.get("source_dir"):
            candidate = self.runtimes_dir / cfg["id"] / "python.exe"
            if not candidate.is_file():
                candidate = self.base_python
        else:
            candidate = self.base_python
        if candidate is None or not candidate.is_file():
            raise MCPManagerError("Private Python runtime missing; reinstall NOVA MCP Manager or set runtime_path.")
        return Path(candidate)

    def _build_stdio(self, cfg: dict[str, Any]):
        command = cfg["command"]
        runtime = cfg.get("runtime", "system")
        if runtime == "python" and command in {"python", "python3", "py"}:
            command = str(self._python_for(cfg))
        elif runtime == "node" and command in {"node", "node.exe"}:
            if cfg.get("runtime_path"):
                command = str(Path(cfg["runtime_path"]).expanduser().resolve())
            else:
                command = shutil.which("node") or ""
                if not command:
                    raise MCPManagerError("Node.js not found; configure a trusted node executable path.")
        elif cfg.get("runtime_path"):
            command = str(Path(cfg["runtime_path"]).expanduser().resolve())
        elif not Path(command).is_absolute() and shutil.which(command) is None:
            local_candidate = Path(cfg.get("cwd") or ".") / command
            if local_candidate.is_file():
                command = str(local_candidate.resolve())
            else:
                raise MCPManagerError("Executable not found: " + command)
        cwd = cfg.get("cwd") or cfg.get("source_dir")
        if cwd:
            cwd = str(Path(cwd).expanduser().resolve())
            if not Path(cwd).is_dir():
                raise MCPManagerError("Working directory does not exist: " + cwd)
        # Do not leak the NOVA host's complete environment (which may contain
        # model tokens or unrelated credentials) into third-party MCP processes.
        safe_host_names = {
            "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
            "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "TMPDIR",
            "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES",
            "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR",
            "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
        }
        env = {
            key: value for key, value in os.environ.items()
            if key.upper() in safe_host_names
        }
        env.update(self._resolve_env(cfg.get("env", {})))
        env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "MCP_LOG_LEVEL": "WARNING"})
        if cfg.get("source_dir"):
            import_paths = []
            site_packages = self.runtimes_dir / cfg["id"] / "Lib" / "site-packages"
            project_src = Path(cfg["source_dir"]) / "src"
            if site_packages.is_dir():
                import_paths.append(str(site_packages))
            if project_src.is_dir():
                import_paths.append(str(project_src))
            if import_paths:
                inherited_pythonpath = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = os.pathsep.join(import_paths + ([inherited_pythonpath] if inherited_pythonpath else []))
        return [command, *cfg.get("args", [])], cwd, env

    def add_server(self, config: Mapping[str, Any]) -> dict[str, Any]:
        cfg = self.validate(config, allow_source=True)
        with self.lock:
            if cfg["id"] in self.records:
                raise MCPManagerError("Server id already exists.")
            self.records[cfg["id"]] = {"config": cfg, "status": "stopped", "error": None,
                                       "server_info": {}, "tools": [], "connected_at": None}
            self.logs[cfg["id"]] = deque(maxlen=200)
            self._log(cfg["id"], "Configuration saved. Server has not been started.")
            self._save()
        return self.summary(cfg["id"])

    def import_json_config(self, payload: Mapping[str, Any]) -> list[dict[str, Any]]:
        raw = payload.get("mcpServers", payload.get("mcp_servers")) if isinstance(payload, Mapping) else None
        if not isinstance(raw, Mapping) or not raw:
            raise MCPManagerError("JSON config must contain a non-empty mcpServers object.")
        created = []
        for raw_id, value in raw.items():
            if not isinstance(value, Mapping):
                continue
            cfg = dict(value)
            cfg["id"] = TOOL_SLUG_RE.sub("-", str(raw_id)).strip(".-_").lower()[:48] or "server"
            cfg.setdefault("name", str(raw_id))
            cfg.setdefault("transport", "streamable-http" if cfg.get("url") else "stdio")
            if cfg.get("command") in {"python", "python3", "py"}:
                cfg.setdefault("runtime", "python")
            created.append(self.add_server(cfg))
        if not created:
            raise MCPManagerError("No valid MCP server entries were found.")
        return created

    def _client_log(self, sid: str, message: str) -> None:
        cfg = self.records.get(sid, {}).get("config", {})
        secrets = []
        for raw in list(cfg.get("env", {}).values()) + list(cfg.get("headers", {}).values()):
            if isinstance(raw, dict) and raw.get("env"):
                value = os.environ.get(str(raw["env"]))
                if value:
                    secrets.append(value)
        for secret in sorted(secrets, key=len, reverse=True):
            message = message.replace(secret, "[REDACTED]")
        self._log(sid, message)

    def connect_server(self, server_id: str, confirmed: bool = False) -> dict[str, Any]:
        if not confirmed:
            raise MCPManagerError("Explicit user confirmation is required before starting this server.")
        with self.lock:
            rec = self.records.get(server_id)
            if not rec:
                raise MCPManagerError("MCP server not found.")
            if server_id in self.clients and self.clients[server_id].connected:
                return self.summary(server_id)
            cfg = rec["config"]
            if not cfg.get("enabled", True):
                raise MCPManagerError("MCP server is disabled. Enable it before connecting.")
            perms = self._required_permissions(cfg)
            rec.update(status="connecting", error=None)
            self._log(server_id, "Connecting over " + cfg["transport"] + ".")
        client: MCPClient | None = None
        try:
            self._authorize("mcp.connect." + server_id, perms)
            timeout = cfg["timeout_seconds"]
            if cfg["transport"] == "stdio":
                command, cwd, env = self._build_stdio(cfg)
                self._log(server_id, "Starting child process: " + Path(command[0]).name)
                client = StdioMCPClient(command, cwd=cwd, env=env, timeout=timeout,
                    logger=self.logger, log_callback=lambda line: self._client_log(server_id, line),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                from urllib.parse import urlparse
                host = urlparse(cfg["url"]).hostname
                if host not in {"localhost", "127.0.0.1", "::1"} and "network.access" not in perms:
                    raise MCPManagerError("Remote MCP servers require the network.access capability.")
                client = StreamableHTTPMCPClient(cfg["url"], headers=self._resolve_env(cfg.get("headers", {})),
                                                 timeout=timeout, logger=self.logger)
            connected = client.connect()
            names: dict[str, str] = {}
            registered_ids: list[str] = []
            visible_tools: list[dict[str, Any]] = []
            for item in connected["tools"]:
                remote = str(item["name"])
                raw_schema = item.get("inputSchema") or item.get("input_schema") or {"type": "object"}
                if isinstance(client, StreamableHTTPMCPClient) and client.protocol_version == "2026-07-28":
                    valid, schema_error = client.validate_tool_schema(raw_schema)
                    if not valid:
                        self._log(server_id, "Excluded HTTP tool " + remote + ": " + str(schema_error))
                        continue
                slug = TOOL_SLUG_RE.sub("_", remote).strip("._-") or "tool"
                suffix = hashlib.sha1(remote.encode("utf-8")).hexdigest()[:8]
                tool_id = "mcp." + server_id + "." + slug[:48] + "." + suffix
                schema = clean_schema(raw_schema, True)
                description = str(item.get("description") or ("MCP tool " + remote))[:4000]
                required = tuple(perms)
                def handler(data, _tool_context, sid=server_id, upstream=remote, upstream_schema=raw_schema):
                    return self.call_tool(sid, upstream, data, input_schema=upstream_schema)
                self.register_tool(ToolDefinition(
                    id=tool_id, plugin_id=self.context.plugin_id,
                    description="[MCP " + cfg["name"] + "] " + description,
                    handler=handler, permissions=required, input_schema=schema))
                registered_ids.append(tool_id)
                names[remote] = tool_id
                visible_tools.append({
                    "name": remote,
                    "description": str(item.get("description") or ""),
                    "input_schema": schema,
                    "tool_id": tool_id,
                })
            with self.lock:
                self.clients[server_id] = client
                self.tool_ids[server_id] = names
                rec["tools"] = visible_tools
                rec.update(status="connected", error=None, server_info=connected.get("server_info") or {},
                           connected_at=time.strftime("%Y-%m-%d %H:%M:%S"))
                cfg["approved"] = True
                self._save()
                self._log(server_id, "Connected. Registered " + str(len(names)) + " tools.")
            if isinstance(client, StdioMCPClient) and client.process is not None:
                threading.Thread(
                    target=self._watch_stdio_exit,
                    args=(server_id, client),
                    name="NOVA-MCP-watch-" + server_id,
                    daemon=True,
                ).start()
            return self.summary(server_id)
        except Exception as exc:
            if isinstance(client, StdioMCPClient) and client.process is not None:
                process = client.process
                self._log(
                    server_id,
                    "STDIO process diagnostic: pid=" + str(process.pid)
                    + " returncode=" + str(process.poll())
                    + " running=" + str(client.running),
                )
            if client:
                try:
                    client.close()
                except Exception:
                    pass
            for tool_id in self.tool_ids.pop(server_id, {}).values():
                self.unregister_tool(tool_id)
            for tool_id in locals().get("registered_ids", []):
                self.unregister_tool(tool_id)
            with self.lock:
                rec = self.records.get(server_id)
                if rec:
                    rec.update(status="error", error=str(exc), tools=[])
                self._log(server_id, "Connection failed: " + str(exc))
            raise

    def call_tool(self, server_id: str, remote_name: str, arguments: Mapping[str, Any], input_schema: dict[str, Any] | None = None) -> Any:
        with self.lock:
            client = self.clients.get(server_id)
            rec = self.records.get(server_id)
            if not client or not rec or rec["status"] != "connected":
                raise MCPManagerError("MCP server disconnected. Connect it from the MCP Manager page first.")
        try:
            return client.call_tool(remote_name, dict(arguments or {}), input_schema=input_schema)
        except Exception as exc:
            self._log(server_id, "Tool " + remote_name + " failed: " + str(exc))
            if isinstance(exc, (MCPTransportError, MCPTimeoutError)):
                self._mark_disconnected(server_id, "MCP transport failed: " + str(exc))
            elif isinstance(client, StdioMCPClient) and not client.running:
                self._mark_disconnected(server_id, "MCP child process exited.")
            raise

    def _watch_stdio_exit(self, server_id: str, client: StdioMCPClient) -> None:
        process = client.process
        if process is None:
            return
        try:
            code = process.wait()
        except Exception:
            return
        with self.lock:
            still_current = self.clients.get(server_id) is client
            record = self.records.get(server_id)
            active = bool(record and record.get("status") == "connected")
        if still_current and active:
            self._mark_disconnected(server_id, "MCP process exited (code " + str(code) + ").")

    def _mark_disconnected(self, server_id: str, reason: str) -> None:
        with self.lock:
            client = self.clients.pop(server_id, None)
            ids = self.tool_ids.pop(server_id, {})
            rec = self.records.get(server_id)
            if rec:
                rec.update(status="error", error=reason, tools=[], connected_at=None)
        if client:
            try:
                client.close()
            except Exception:
                pass
        for tool_id in ids.values():
            self.unregister_tool(tool_id)
        self._log(server_id, reason + " Dynamic tools unregistered.")

    def disconnect_server(self, server_id: str) -> dict[str, Any]:
        with self.lock:
            rec = self.records.get(server_id)
            if not rec:
                raise MCPManagerError("MCP server not found.")
            client = self.clients.pop(server_id, None)
            ids = self.tool_ids.pop(server_id, {})
        close_error = None
        if client:
            try:
                client.close()
            except Exception as exc:
                close_error = str(exc)
                self.logger.warning("MCP transport close failed for %s: %s", server_id, exc)
        # Registry cleanup must happen even if the child process or HTTP session
        # fails to close cleanly; stale dynamic tools must never remain callable.
        for tool_id in ids.values():
            self.unregister_tool(tool_id)
        with self.lock:
            rec.update(status="stopped", error=close_error, tools=[], connected_at=None)
            self._log(server_id, "Disconnected; removed " + str(len(ids)) + " dynamic tools.")
        return self.summary(server_id)

    def restart_server(self, server_id: str, confirmed: bool = False) -> dict[str, Any]:
        self.disconnect_server(server_id)
        return self.connect_server(server_id, confirmed=confirmed)

    def test_server(self, server_id: str) -> dict[str, Any]:
        with self.lock:
            client = self.clients.get(server_id)
        if not client or not client.connected:
            return {"ok": False, "status": "disconnected", "message": "Connect the server first."}
        try:
            return {"ok": True, "status": "connected", "result": client.health_check()}
        except Exception as exc:
            if isinstance(exc, (MCPTransportError, MCPTimeoutError)):
                self._mark_disconnected(server_id, "MCP health check failed: " + str(exc))
            return {"ok": False, "status": "error", "message": str(exc)}

    def start_autostart(self) -> list[dict[str, Any]]:
        """Start only previously approved servers with explicitly non-interactive grants."""
        candidates = [
            sid for sid, record in self.records.items()
            if record["config"].get("enabled", True)
            and record["config"].get("autostart", False)
            and record["config"].get("approved", False)
        ]
        started: list[dict[str, Any]] = []
        for server_id in candidates:
            cfg = self.records[server_id]["config"]
            needed = self._required_permissions(cfg)
            safe_for_autostart = all(
                isinstance(self.permission_policy.get(capability), dict)
                and bool(self.permission_policy[capability].get("allowed", False))
                and not bool(self.permission_policy[capability].get("require_confirmation", True))
                for capability in needed
            )
            if not safe_for_autostart:
                self._log(server_id, "Autostart skipped: a required capability is denied or requires interactive confirmation.")
                continue
            try:
                started.append(self.connect_server(server_id, confirmed=True))
            except Exception as exc:
                self._log(server_id, "Autostart failed: " + str(exc))
                self.logger.warning("MCP autostart failed for %s: %s", server_id, exc)
        return started
    def set_enabled(self, server_id: str, enabled: bool) -> dict[str, Any]:
        rec = self.records.get(server_id)
        if not rec:
            raise MCPManagerError("MCP server not found.")
        if not enabled:
            self.disconnect_server(server_id)
        rec["config"]["enabled"] = bool(enabled)
        self._save()
        self._log(server_id, "Server " + ("enabled." if enabled else "disabled."))
        return self.summary(server_id)
    def set_autostart(self, server_id: str, enabled: bool) -> dict[str, Any]:
        rec = self.records.get(server_id)
        if not rec:
            raise MCPManagerError("MCP server not found.")
        rec["config"]["autostart"] = bool(enabled)
        self._save()
        return self.summary(server_id)

    def delete_server(self, server_id: str) -> dict[str, Any]:
        self.disconnect_server(server_id)
        with self.lock:
            rec = self.records.pop(server_id)
            self.logs.pop(server_id, None)
            self._save()
        source = rec["config"].get("source_dir")
        if source and Path(source).resolve().is_relative_to(self.sources_dir.resolve()):
            shutil.rmtree(Path(source), ignore_errors=True)
        shutil.rmtree(self.runtimes_dir / server_id, ignore_errors=True)
        return {"ok": True, "id": server_id}

    def summary(self, server_id: str) -> dict[str, Any]:
        rec = self.records.get(server_id)
        if not rec:
            raise MCPManagerError("MCP server not found.")
        cfg = rec["config"]
        public = {k: v for k, v in cfg.items() if k not in {"env", "headers", "runtime_path"}}
        return {
            "id": server_id, "name": cfg["name"], "description": cfg.get("description", ""),
            "transport": cfg["transport"], "status": rec["status"], "enabled": cfg.get("enabled", True),
            "autostart": cfg.get("autostart", False), "permissions": list(cfg.get("permissions", [])),
            "tool_count": len(rec.get("tools", [])), "tools": list(rec.get("tools", [])),
            "server_info": rec.get("server_info", {}), "error": rec.get("error"),
            "connected_at": rec.get("connected_at"), "source_dir": cfg.get("source_dir"), "config": public,
        }

    def list_servers(self) -> list[dict[str, Any]]:
        return [self.summary(sid) for sid in sorted(self.records)]

    def list_tools(self, server_id: str | None = None) -> list[dict[str, Any]]:
        ids = [server_id] if server_id else sorted(self.records)
        return [tool for sid in ids if sid in self.records for tool in self.records[sid].get("tools", [])]

    def get_logs(self, server_id: str) -> list[str]:
        if server_id not in self.records:
            raise MCPManagerError("MCP server not found.")
        return list(self.logs.get(server_id, []))

    def import_zip(self, archive: Path) -> dict[str, Any]:
        archive = Path(archive).resolve()
        if not archive.is_file() or archive.stat().st_size > 100 * 1024 * 1024:
            raise MCPManagerError("ZIP file must exist and be at most 100 MB.")
        source_id = uuid.uuid4().hex[:12]
        stage = self.sources_dir / (".stage-" + source_id)
        stage.mkdir(parents=True, exist_ok=False)
        try:
            with zipfile.ZipFile(archive) as zipped:
                members = zipped.infolist()
                if len(members) > 10000:
                    raise MCPManagerError("ZIP has too many entries.")
                roots, expanded = set(), 0
                for item in members:
                    relative = PurePosixPath(item.filename.replace("\\", "/"))
                    if relative.is_absolute() or ".." in relative.parts or not relative.parts or ":" in relative.parts[0]:
                        raise MCPManagerError("Unsafe ZIP path rejected.")
                    if (item.external_attr >> 16) & 0o170000 == 0o120000:
                        raise MCPManagerError("ZIP symlink rejected.")
                    expanded += int(item.file_size)
                    if expanded > 500 * 1024 * 1024:
                        raise MCPManagerError("ZIP expands beyond 500 MB.")
                    if relative.parts[0] != "__MACOSX":
                        roots.add(relative.parts[0])
                if len(roots) != 1:
                    raise MCPManagerError("ZIP must have one top-level project directory.")
                root_name = next(iter(roots))
                for item in members:
                    relative = PurePosixPath(item.filename.replace("\\", "/"))
                    if item.is_dir() or relative.parts[0] == "__MACOSX":
                        continue
                    target = (stage.joinpath(*relative.parts)).resolve()
                    if not target.is_relative_to(stage.resolve()):
                        raise MCPManagerError("ZIP entry escapes extraction directory.")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zipped.open(item, "r") as source, target.open("wb") as target_file:
                        shutil.copyfileobj(source, target_file)
            project = stage / root_name
            final_path = self.sources_dir / source_id
            project.replace(final_path)
            return self._inspect_project(source_id, final_path)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _inspect_project(self, source_id: str, root: Path) -> dict[str, Any]:
        pyproject = root / "pyproject.toml"
        files = [str(x.relative_to(root)).replace("\\", "/") for x in root.rglob("*") if x.is_file()]
        if len(files) > 20000:
            raise MCPManagerError("Project contains too many files.")
        configs, suggestions = [], []
        for name in files:
            if Path(name).name.lower() not in {"mcp.json", ".mcp.json", "mcp.config.json", "claude_desktop_config.json"}:
                continue
            configs.append(name)
            try:
                payload = json.loads((root / name).read_text(encoding="utf-8"))
                servers = payload.get("mcpServers", payload.get("mcp_servers")) if isinstance(payload, dict) else None
                if isinstance(servers, dict):
                    for raw_id, value in servers.items():
                        if isinstance(value, dict):
                            suggestion = dict(value)
                            suggestion["id"] = TOOL_SLUG_RE.sub("-", str(raw_id)).strip(".-_").lower()[:48]
                            suggestion["name"] = str(raw_id)
                            suggestion["transport"] = "streamable-http" if suggestion.get("url") else "stdio"
                            suggestion["source_dir"] = str(root)
                            suggestions.append(suggestion)
            except Exception:
                pass
        package_file = root / "package.json"
        if package_file.is_file():
            try:
                package = json.loads(package_file.read_text(encoding="utf-8"))
                deps = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
                main = str(package.get("main") or "index.js")
                if "@modelcontextprotocol/sdk" in deps and (root / main).is_file():
                    suggestions.append({"id": root.name.lower().replace(" ", "-")[:48],
                        "name": package.get("name", root.name), "description": "Detected Node.js MCP SDK; review before execution.",
                        "transport": "stdio", "runtime": "node", "command": "node", "args": [main],
                        "source_dir": str(root), "cwd": str(root)})
            except Exception:
                pass
        pyfiles = [name for name in files if name.endswith(".py")]
        requirements = root / "requirements.txt"
        has_mcp = False
        if requirements.is_file():
            has_mcp = any("mcp" in line.lower() and line.strip() and not line.lstrip().startswith("#")
                          for line in requirements.read_text(encoding="utf-8").splitlines())
        if (root / "pyproject.toml").is_file():
            try:
                with (root / "pyproject.toml").open("rb") as stream:
                    deps = tomllib.load(stream).get("project", {}).get("dependencies", [])
                has_mcp = has_mcp or any("mcp" in str(dep).lower() for dep in deps)
            except Exception:
                pass
        if has_mcp and pyfiles and not suggestions:
            entry = next((name for name in ("server.py", "main.py", "app.py") if name in files), None)
            suggestion_args = [entry] if entry else []
            description = "Python MCP dependency detected; confirm the entry point before execution."
            if pyproject.is_file():
                try:
                    with pyproject.open("rb") as stream:
                        project_data = tomllib.load(stream)
                    scripts = project_data.get("project", {}).get("scripts", {})
                    for script_name, target_spec in scripts.items():
                        module_name, separator, function_name = str(target_spec).partition(":")
                        function_name = function_name.split("[", 1)[0].strip()
                        if separator and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", module_name) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", function_name):
                            wrapper = "import importlib; getattr(importlib.import_module(" + repr(module_name) + "), " + repr(function_name) + ")()"
                            suggestion_args = ["-c", wrapper, "stdio"]
                            description = "Detected Python console entry point '" + str(script_name) + "' in pyproject.toml."
                            break
                except Exception:
                    pass
            suggestions.append({"id": root.name.lower().replace(" ", "-")[:48], "name": root.name,
                "description": description, "transport": "stdio", "runtime": "python", "command": "python",
                "args": suggestion_args, "source_dir": str(root), "cwd": str(root)})
        license_files = [x for x in files if Path(x).name.lower() in {"license", "license.txt", "copying"}]
        license_preview = {}
        for name in license_files[:4]:
            try:
                license_path = root / name
                if license_path.stat().st_size <= 16 * 1024:
                    license_preview[name] = license_path.read_text(encoding="utf-8", errors="replace")[:4000]
            except OSError:
                continue
        return {"source_id": source_id, "source_dir": str(root), "project_name": root.name,
            "file_count": len(files), "sample_files": files[:80], "config_candidates": configs,
            "suggestions": suggestions, "has_requirements": requirements.is_file(),
            "has_pyproject": (root / "pyproject.toml").is_file(), "detected_python_mcp": has_mcp,
            "license_files": license_files, "license_preview": license_preview,
            "message": "Extracted for review only. No command ran and no dependency was installed."}

    def configure_imported_source(self, source_id: str, config: Mapping[str, Any]) -> dict[str, Any]:
        root = (self.sources_dir / source_id).resolve()
        if not root.is_dir() or not root.is_relative_to(self.sources_dir.resolve()):
            raise MCPManagerError("Imported project not found.")
        cfg = dict(config)
        if cfg.get("transport", "stdio") != "stdio":
            raise MCPManagerError("Imported local project must use STDIO transport.")
        cfg["source_dir"] = str(root)
        cfg.setdefault("cwd", str(root))
        return self.add_server(cfg)

    def _private_runtime_copy(self, server_id: str) -> Path:
        if self.base_python is None:
            raise MCPManagerError("Bundled private Python runtime is missing.")
        target = self.runtimes_dir / server_id
        python = target / "python.exe"
        if not python.is_file():
            shutil.copytree(self.base_python.parent, target, dirs_exist_ok=True)
            (target / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
        return python

    def install_python_dependencies(self, server_id: str, confirmed: bool = False) -> dict[str, Any]:
        if not confirmed:
            raise MCPManagerError("User approval is required before dependency installation.")
        rec = self.records.get(server_id)
        if not rec:
            raise MCPManagerError("MCP server not found.")
        cfg = rec["config"]
        if not cfg.get("source_dir") or cfg.get("runtime") != "python":
            raise MCPManagerError("Only imported Python MCP projects are eligible.")
        root = Path(cfg["source_dir"]).resolve()
        requirements = root / "requirements.txt"
        pyproject = root / "pyproject.toml"
        if not requirements.is_file() and not pyproject.is_file():
            raise MCPManagerError("No requirements.txt or pyproject.toml found. Configure dependencies manually.")
        self._authorize("mcp.install-dependencies." + server_id, ["process.execute", "network.access"])
        python = self._private_runtime_copy(server_id)
        target = python.parent / "Lib" / "site-packages"
        base_args = [
            str(python), "-m", "pip", "install",
            "--disable-pip-version-check", "--no-warn-script-location",
            "--target", str(target),
        ]
        commands: list[list[str]] = []
        if pyproject.is_file():
            try:
                with pyproject.open("rb") as stream:
                    project_data = tomllib.load(stream)
                build_requires = project_data.get("build-system", {}).get("requires", [])
                if not isinstance(build_requires, list):
                    raise MCPManagerError("pyproject build-system.requires must be an array.")
            except MCPManagerError:
                raise
            except Exception as exc:
                raise MCPManagerError("Could not parse pyproject.toml: " + str(exc)) from exc
            # Install PEP 517 build backends (e.g. hatchling) into this private
            # runtime before building the local project. --no-build-isolation is
            # then safe because the build backend is already importable here.
            if build_requires:
                commands.append([*base_args, *[str(item) for item in build_requires]])
            commands.append([
                str(python), "-m", "pip", "install", "--no-build-isolation",
                "--disable-pip-version-check", "--no-warn-script-location",
                "--target", str(target), str(root),
            ])
        elif requirements.is_file():
            commands.append([*base_args, "-r", str(requirements)])
        combined_output: list[str] = []
        self._log(server_id, "Installing approved dependencies into an isolated runtime.")
        for index, command in enumerate(commands, start=1):
            try:
                result = subprocess.run(
                    command, cwd=str(root), capture_output=True, text=True,
                    timeout=900, check=False, shell=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise MCPManagerError(
                    "Dependency installation exceeded 15 minutes during step " + str(index) + "."
                ) from exc
            stdout = result.stdout[-3000:]
            stderr = result.stderr[-5000:]
            combined_output.extend([stdout, stderr])
            self._client_log(server_id, stdout)
            self._client_log(server_id, stderr)
            if result.returncode:
                details = "\n".join(self.get_logs(server_id)[-6:])
                raise MCPManagerError(
                    "pip failed during dependency step " + str(index) +
                    "; inspect the server log. Last output:\n" + details[-7000:]
                )
        cfg["runtime_path"] = str(python)
        self._save()
        return {"ok": True, "runtime_path": str(python), "message": "Dependencies installed per server."}

    def start_autostart(self) -> list[dict[str, Any]]:
        started = []
        for sid, rec in list(self.records.items()):
            cfg = rec["config"]
            if not cfg.get("autostart") or not cfg.get("approved") or not cfg.get("enabled", True):
                continue
            needed = self._required_permissions(cfg)
            if any(not isinstance(self.permission_policy.get(x), dict)
                or not self.permission_policy[x].get("allowed", False)
                or self.permission_policy[x].get("require_confirmation", True) for x in needed):
                self._log(sid, "Autostart skipped; capability is denied or requires interactive approval.")
                continue
            try:
                started.append(self.connect_server(sid, confirmed=True))
            except Exception as exc:
                self._log(sid, "Autostart failed: " + str(exc))
        return started

    def set_autostart(self, server_id: str, enabled: bool) -> dict[str, Any]:
        rec = self.records.get(server_id)
        if not rec:
            raise MCPManagerError("MCP server not found.")
        rec["config"]["autostart"] = bool(enabled)
        self._save()
        return self.summary(server_id)

    def delete_server(self, server_id: str) -> dict[str, Any]:
        self.disconnect_server(server_id)
        with self.lock:
            rec = self.records.pop(server_id)
            self.logs.pop(server_id, None)
            self._save()
        source = rec["config"].get("source_dir")
        if source and Path(source).resolve().is_relative_to(self.sources_dir.resolve()):
            shutil.rmtree(Path(source), ignore_errors=True)
        shutil.rmtree(self.runtimes_dir / server_id, ignore_errors=True)
        return {"ok": True, "id": server_id}

    def summary(self, server_id: str) -> dict[str, Any]:
        rec = self.records.get(server_id)
        if not rec:
            raise MCPManagerError("MCP server not found.")
        cfg = rec["config"]
        public = {k: v for k, v in cfg.items() if k not in {"env", "headers", "runtime_path"}}
        return {"id": server_id, "name": cfg["name"], "description": cfg.get("description", ""),
            "transport": cfg["transport"], "status": rec["status"], "enabled": cfg.get("enabled", True),
            "autostart": cfg.get("autostart", False), "permissions": list(cfg.get("permissions", [])),
            "tool_count": len(rec.get("tools", [])), "tools": list(rec.get("tools", [])),
            "server_info": rec.get("server_info", {}), "error": rec.get("error"),
            "connected_at": rec.get("connected_at"), "source_dir": cfg.get("source_dir"), "config": public}

    def list_servers(self) -> list[dict[str, Any]]:
        return [self.summary(sid) for sid in sorted(self.records)]

    def list_tools(self, server_id: str | None = None) -> list[dict[str, Any]]:
        ids = [server_id] if server_id else sorted(self.records)
        return [tool for sid in ids if sid in self.records for tool in self.records[sid].get("tools", [])]

    def get_logs(self, server_id: str) -> list[str]:
        if server_id not in self.records:
            raise MCPManagerError("MCP server not found.")
        return list(self.logs.get(server_id, []))

    def shutdown(self) -> None:
        for sid in list(self.clients):
            try:
                self.disconnect_server(sid)
            except Exception:
                self.logger.exception("Failed to stop MCP server %s.", sid)
