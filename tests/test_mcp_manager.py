from __future__ import annotations

import base64
import json
import logging
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "packaging"
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from core.executor import Executor
from core.router import Router
from types import SimpleNamespace
from core.permission_manager import PermissionManager
from core.tool_registry import ToolRegistry
from interfaces.plugin_interface import PluginContext
from nova_mcp_manager.mcp_manager import MCPServerManager, MCPManagerError
from nova_mcp_manager.mcp_protocol import (
    MCPProtocolError, MCPTimeoutError, StdioMCPClient, StreamableHTTPMCPClient,
)


def write_stub_server(path: Path, *, slow_tools_list: bool = False) -> None:
    script = r'''
import json
import sys
import time

SLOW = __SLOW__

for line in sys.stdin:
    try:
        request = json.loads(line)
    except Exception:
        continue
    request_id = request.get("id")
    method = request.get("method")
    if method == "notifications/initialized":
        continue
    if method == "server/discover":
        response = {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "legacy test server"}}
    elif method == "initialize":
        params = request.get("params", {})
        response = {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "serverInfo": {"name": "NOVA test server", "version": "1.0.0"},
            "capabilities": {"tools": {"listChanged": True}}
        }}
    elif method == "tools/list":
        if SLOW:
            time.sleep(2.0)
        response = {"jsonrpc": "2.0", "id": request_id, "result": {
            "tools": [{
                "name": "multiply",
                "description": "Multiply two integers and return their product.",
                "inputSchema": {
                    "type": "object",
                    "required": ["a", "b"],
                    "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                    "additionalProperties": False
                }
            }]
        }}
    elif method == "tools/call":
        args = request.get("params", {}).get("arguments", {})
        response = {"jsonrpc": "2.0", "id": request_id, "result": {
            "isError": False, "content": [{"type": "text", "text": str(int(args["a"]) * int(args["b"]))}]
        }}
    elif method == "ping":
        response = {"jsonrpc": "2.0", "id": request_id, "result": {}}
    else:
        response = {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "method not found"}}
    if request_id is not None:
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()
'''
    path.write_text(script.replace("__SLOW__", "True" if slow_tools_list else "False"), encoding="utf-8")


class MCPServerManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_local = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(self.root / "local")
        self.policy = PermissionManager({
            "capabilities": {
                "process.execute": {"allowed": True, "require_confirmation": False},
                "network.access": {"allowed": True, "require_confirmation": False},
                "filesystem.read": {"allowed": True, "require_confirmation": False},
                "filesystem.write": {"allowed": True, "require_confirmation": False},
                "user_data.access": {"allowed": False, "require_confirmation": True},
                "nova.tools": {"allowed": False, "require_confirmation": True},
            }
        })
        self.registry = ToolRegistry(self.policy)
        declared = {"process.execute", "network.access", "filesystem.read", "filesystem.write",
                    "user_data.access", "nova.tools"}
        self.context = PluginContext(
            plugin_id="nova.mcp.manager",
            logger=logging.getLogger("test.mcp.manager"),
            plugin_dir=self.root,
            config={"request_timeout_seconds": 2},
            register_tool=lambda definition: self.registry.register(definition, declared_permissions=declared),
            unregister_tool=self.registry.unregister,
            authorize=self.policy.authorize,
            permission_policy=self.policy.policy,
        )
        self.manager = MCPServerManager(self.context)
        self.server_path = self.root / "stub_mcp_server.py"
        write_stub_server(self.server_path)

    def tearDown(self):
        self.manager.shutdown()
        if self.old_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self.old_local
        self.temp.cleanup()

    def add_stdio(self, server_id="local-tools", timeout=2, slow=False):
        if slow:
            write_stub_server(self.server_path, slow_tools_list=True)
        return self.manager.add_server({
            "id": server_id,
            "name": "Local MCP Test",
            "transport": "stdio",
            "runtime": "system",
            "command": sys.executable,
            "args": ["-u", str(self.server_path)],
            "cwd": str(self.root),
            "permissions": [],
            "timeout_seconds": timeout,
        })

    def test_stdio_handshake_tools_registration_real_call_disconnect_and_reconnect(self):
        self.add_stdio()
        connected = self.manager.connect_server("local-tools", confirmed=True)
        self.assertEqual(connected["status"], "connected")
        self.assertEqual(connected["tool_count"], 1)
        self.assertEqual(connected["server_info"]["name"], "NOVA test server")
        tool_id = connected["tools"][0]["tool_id"]
        self.assertTrue(tool_id.startswith("mcp.local-tools.multiply."))
        self.assertIn(tool_id, {item["id"] for item in self.registry.list_tools()})

        result = self.registry.execute(tool_id, {"a": 7, "b": 6})
        self.assertEqual(result["content"][0]["text"], "42")
        self.assertTrue(self.manager.test_server("local-tools")["ok"])

        self.manager.disconnect_server("local-tools")
        self.assertNotIn(tool_id, {item["id"] for item in self.registry.list_tools()})
        self.assertEqual(self.manager.summary("local-tools")["status"], "stopped")

        reconnected = self.manager.connect_server("local-tools", confirmed=True)
        self.assertEqual(reconnected["status"], "connected")
        self.assertEqual(reconnected["tool_count"], 1)
        self.manager.delete_server("local-tools")
        self.assertEqual(self.manager.list_servers(), [])

    def test_coder_selects_and_executes_a_registered_mcp_tool(self):
        self.add_stdio()
        server = self.manager.connect_server("local-tools", confirmed=True)
        tool_id = server["tools"][0]["tool_id"]

        class FakeModelManager:
            logger = logging.getLogger("test.coder")
            def chat(self, role, messages, response_format=None):
                return json.dumps({
                    "route": "tool",
                    "tool_name": tool_id,
                    "tool_input": {"a": 8, "b": 9},
                })

        coder = Executor(FakeModelManager())
        selected = coder.select_tool(
            "Use the available MCP calculator to multiply 8 by 9.",
            self.registry.describe_tools(),
        )
        self.assertEqual(selected, {"tool_name": tool_id, "tool_input": {"a": 8, "b": 9}})
        result = self.registry.execute(selected["tool_name"], selected["tool_input"])
        self.assertEqual(result["content"][0]["text"], "72")

    def test_router_runs_the_tool_selected_by_the_real_executor(self):
        self.add_stdio()
        server = self.manager.connect_server("local-tools", confirmed=True)
        tool_id = server["tools"][0]["tool_id"]

        class FakeClient:
            def list_models(self):
                return ["fake-planner", "fake-coder"]

        class FakeModelManager:
            logger = logging.getLogger("test.router.coder")
            model_roles = {"planner": "fake-planner", "executor": "fake-coder"}
            client = FakeClient()
            def chat(self, role, messages, response_format=None):
                return json.dumps({
                    "route": "tool",
                    "tool_name": tool_id,
                    "tool_input": {"a": 6, "b": 7},
                })

        class FakePlanner:
            def __init__(self):
                self.model_manager = FakeModelManager()
            def create_plan(self, request, tools):
                return SimpleNamespace(route="code", task=request, tool_name=None, tool_input=None)
            def finalize(self, request, result, source):
                return "Coder tool result: " + str(result)

        router = Router(FakePlanner(), Executor(FakeModelManager()), self.registry)
        answer = router.handle("Write code to multiply 6 by 7 using the available MCP tool.")
        self.assertIn("42", answer)
        self.assertIn("42", answer)

    def test_http_rejects_plain_http_remote_and_url_credentials(self):
        with self.assertRaises(MCPManagerError):
            self.manager.add_server({
                "id": "remote-http", "transport": "streamable-http",
                "url": "http://example.invalid/mcp",
            })
        with self.assertRaises(MCPManagerError):
            self.manager.add_server({
                "id": "url-secret", "transport": "streamable-http",
                "url": "https://user:password@example.invalid/mcp",
            })

    def test_connection_requires_explicit_confirmation(self):
        self.add_stdio()
        with self.assertRaises(MCPManagerError):
            self.manager.connect_server("local-tools", confirmed=False)
        self.assertEqual(self.manager.summary("local-tools")["status"], "stopped")

    def test_permission_denial_blocks_starting_stdio_process(self):
        denied = PermissionManager({"capabilities": {
            "process.execute": {"allowed": False, "require_confirmation": True}
        }})
        context = PluginContext(
            plugin_id="nova.mcp.manager", logger=logging.getLogger("test.denied"),
            plugin_dir=self.root, config={},
            register_tool=lambda _definition: None,
            unregister_tool=lambda _tool_id: None,
            authorize=denied.authorize, permission_policy=denied.policy,
        )
        manager = MCPServerManager(context)
        try:
            manager.add_server({
                "id": "denied-server", "transport": "stdio", "command": sys.executable,
                "args": ["-u", str(self.server_path)], "permissions": [],
            })
            with self.assertRaises(Exception):
                manager.connect_server("denied-server", confirmed=True)
            self.assertEqual(manager.summary("denied-server")["status"], "error")
            self.assertNotIn("denied-server", manager.clients)
        finally:
            manager.shutdown()

    def test_timeout_marks_error_and_does_not_leave_registered_tools(self):
        self.add_stdio(timeout=0.25, slow=True)
        with self.assertRaises(MCPTimeoutError):
            self.manager.connect_server("local-tools", confirmed=True)
        self.assertEqual(self.manager.summary("local-tools")["status"], "error")
        self.assertEqual(self.registry.list_tools(), [])

    def test_child_environment_does_not_inherit_unrelated_host_secrets(self):
        os.environ["NOVA_MCP_QA_SECRET"] = "host-secret-should-not-leak"
        self.add_stdio()
        command, cwd, env = self.manager._build_stdio(self.manager.records["local-tools"]["config"])
        self.assertNotIn("NOVA_MCP_QA_SECRET", env)
        self.assertNotIn("host-secret-should-not-leak", repr(env))
        self.assertEqual(env["PYTHONUTF8"], "1")
        os.environ.pop("NOVA_MCP_QA_SECRET", None)

    def test_json_config_import_and_sensitive_values_must_be_environment_references(self):
        items = self.manager.import_json_config({
            "mcpServers": {
                "local-test": {
                    "command": sys.executable, "args": ["-u", str(self.server_path)],
                    "transport": "stdio", "env": {"MCP_STDIO": "1"}
                }
            }
        })
        self.assertEqual(items[0]["id"], "local-test")
        with self.assertRaises(MCPManagerError):
            self.manager.add_server({
                "id": "unsafe-secret", "transport": "stdio", "command": sys.executable,
                "env": {"API_TOKEN": "do-not-store"},
            })
        self.assertNotIn("do-not-store", self.manager.state_file.read_text(encoding="utf-8"))

    def test_zip_import_scans_project_without_running_or_installing_it(self):
        sentinel = self.root / "SHOULD_NOT_EXIST"
        archive = self.root / "project.zip"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("sample-mcp/server.py",
                "from pathlib import Path\nPath(" + repr(str(sentinel)) + ").write_text('executed')\n")
            zipped.writestr("sample-mcp/requirements.txt", "mcp>=1.0\n")
            zipped.writestr("sample-mcp/LICENSE", "Apache-2.0")
        report = self.manager.import_zip(archive)
        self.assertTrue(report["detected_python_mcp"])
        self.assertTrue(report["has_requirements"])
        self.assertIn("LICENSE", report["license_files"])
        self.assertFalse(sentinel.exists())
        self.assertIn("No command ran", report["message"])

    def test_zip_traversal_is_rejected(self):
        archive = self.root / "unsafe.zip"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("../outside.txt", "unsafe")
        with self.assertRaises(MCPManagerError):
            self.manager.import_zip(archive)

    def test_autostart_runs_only_preapproved_servers_with_noninteractive_policy(self):
        self.manager.add_server({
            "id": "autostart-server",
            "name": "Approved autostart",
            "transport": "stdio",
            "runtime": "system",
            "command": sys.executable,
            "args": ["-u", str(self.server_path)],
            "cwd": str(self.root),
            "permissions": [],
            "autostart": True,
            "approved": True,
            "enabled": True,
            "timeout_seconds": 2,
        })
        self.policy.policy["process.execute"]["require_confirmation"] = True
        started = self.manager.start_autostart()
        self.assertEqual(started, [])
        self.assertEqual(self.manager.summary("autostart-server")["status"], "stopped")
        self.assertTrue(any("Autostart skipped" in line for line in self.manager.get_logs("autostart-server")))

        self.policy.policy["process.execute"]["require_confirmation"] = False
        started = self.manager.start_autostart()
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["status"], "connected")
        self.manager.disconnect_server("autostart-server")
        self.manager.delete_server("autostart-server")

    def test_server_state_persists_without_auto_start(self):
        self.add_stdio()
        second = MCPServerManager(self.context)
        try:
            self.assertEqual(second.summary("local-tools")["status"], "stopped")
            self.assertFalse(second.summary("local-tools")["autostart"])
            self.assertEqual(second.summary("local-tools")["config"]["command"], sys.executable)
        finally:
            second.shutdown()


class StreamableHTTPMCPClientTests(unittest.TestCase):
    class Handler(BaseHTTPRequestHandler):
        observed_headers = []

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            message = json.loads(self.rfile.read(length).decode("utf-8"))
            method = message.get("method")
            request_id = message.get("id")
            type(self).observed_headers.append({
                "method": self.headers.get("Mcp-Method"),
                "name": self.headers.get("Mcp-Name"),
                "protocol": self.headers.get("MCP-Protocol-Version"),
                "metadata": (message.get("params") or {}).get("_meta", {}),
                "param_greeting": self.headers.get("Mcp-Param-Greeting"),
            })
            if method == "server/discover":
                result = {"supportedVersions": ["2026-07-28"],
                          "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "HTTP Test MCP", "version": "1.0"}},
                          "ttlMs": 60000, "cacheScope": "private"}
            elif method == "tools/list":
                result = {"tools": [{"name": "echo", "description": "Return input text.",
                                    "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "x-mcp-header": "Greeting"}}}}]}
            elif method == "tools/call":
                text = message.get("params", {}).get("arguments", {}).get("text", "")
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            elif method == "ping":
                result = {}
            else:
                result = {}
            if method in {"server/discover", "tools/list", "tools/call"}:
                result["resultType"] = "complete"
            response = {"jsonrpc": "2.0", "id": request_id, "result": result}
            payload = json.dumps(response).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    def test_streamable_http_modern_discovery_tools_and_call(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = StreamableHTTPMCPClient(
            "http://127.0.0.1:" + str(server.server_address[1]) + "/mcp",
            timeout=2,
        )
        try:
            result = client.connect()
            self.assertEqual(result["protocol_version"], "2026-07-28")
            self.assertEqual(result["server_info"]["name"], "HTTP Test MCP")
            self.assertEqual([x["name"] for x in result["tools"]], ["echo"])
            self.assertEqual(client.call_tool("echo", {"text": "سلام"}, input_schema=result["tools"][0]["inputSchema"])["content"][0]["text"], "سلام")
            self.assertEqual(client.health_check(), {"ok": True, "tool_count": 1})
            observed = self.Handler.observed_headers
            self.assertTrue(all(item["protocol"] == "2026-07-28" for item in observed))
            self.assertTrue(all(item["method"] for item in observed))
            tool_call = next(item for item in observed if item["method"] == "tools/call")
            self.assertEqual(tool_call["name"], "echo")
            self.assertEqual(tool_call["metadata"]["io.modelcontextprotocol/protocolVersion"], "2026-07-28")
            self.assertEqual(tool_call["metadata"]["io.modelcontextprotocol/clientInfo"]["name"], "NOVA MCP Manager")
            self.assertTrue(tool_call["param_greeting"].startswith("=?base64?"))
            encoded = tool_call["param_greeting"][9:-2]
            self.assertEqual(base64.b64decode(encoded).decode("utf-8"), "سلام")
        finally:
            client.close()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
