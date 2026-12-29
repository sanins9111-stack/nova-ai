"""Authenticated loopback API used by NOVA's Tauri desktop shell."""
from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from main import build_runtime
from core.conversation_store import ConversationStore
from core.permission_broker import PermissionBroker

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("NOVA_DATA_DIR", str(ROOT))).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
permission_broker = PermissionBroker(timeout_seconds=120)
runtime = build_runtime(ROOT, confirmation_handler=permission_broker.confirm, data_dir=DATA_DIR)
store = ConversationStore(DATA_DIR / "storage" / "nova.sqlite3")
SETTINGS_FILE = DATA_DIR / "settings.local.json"
app = FastAPI(title="NOVA Local API", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
active: dict[str, threading.Event] = {}
active_lock = threading.Lock()
API_TOKEN = os.environ.get("NOVA_API_TOKEN", "")


class ConversationCreate(BaseModel):
    title: str = "گفتگوی جدید"


class RenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ChatBody(BaseModel):
    conversation_id: str
    message: str = Field(min_length=1, max_length=100000)
    model_mode: str = "auto"
    context_messages: int | None = Field(default=None, ge=2, le=100)
    request_id: Optional[str] = None


class SettingsPatch(BaseModel):
    context_messages: int | None = Field(default=None, ge=2, le=100)
    num_ctx: int | None = Field(default=None, ge=1024, le=32768)
    num_predict: int | None = Field(default=None, ge=64, le=8192)


class PermissionDecision(BaseModel):
    approved: bool


class PluginCapabilityPatch(BaseModel):
    allowed: bool
    require_confirmation: bool = True


class ModelRolesPatch(BaseModel):
    planner: str | None = Field(default=None, min_length=1, max_length=128)
    executor: str | None = Field(default=None, min_length=1, max_length=128)


def _load_local_settings() -> None:
    if not SETTINGS_FILE.is_file():
        return
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            if "context_messages" in saved and 2 <= int(saved["context_messages"]) <= 100:
                runtime["config"].settings["context_messages"] = int(saved["context_messages"])
            saved_roles = saved.get("model_roles", {})
            if isinstance(saved_roles, dict):
                for role in ("planner", "executor"):
                    model_name = saved_roles.get(role)
                    if isinstance(model_name, str) and model_name.strip():
                        runtime["config"].model_roles[role] = model_name.strip()
                        runtime["models"].model_roles[role] = model_name.strip()
            options = runtime["config"].settings.setdefault("ollama_options", {})
            live_options = runtime["models"].options
            for key, low, high in (("num_ctx", 1024, 32768), ("num_predict", 64, 8192)):
                value = saved.get(key)
                if isinstance(value, int) and low <= value <= high:
                    options[key] = value
                    live_options[key] = value
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        logging.getLogger("nova.api").exception("Could not read local settings file; using project defaults.")


def _save_local_settings() -> None:
    settings = runtime["config"].settings
    options = settings.get("ollama_options", {})
    payload = {
        "context_messages": int(settings.get("context_messages", 16)),
        "num_ctx": int(options.get("num_ctx", 4096)),
        "num_predict": int(options.get("num_predict", 1024)),
        "model_roles": dict(runtime["config"].model_roles),
    }
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(SETTINGS_FILE)


_load_local_settings()

PLUGIN_PERMISSIONS_FILE = DATA_DIR / "plugin_permissions.local.json"
try:
    if PLUGIN_PERMISSIONS_FILE.is_file():
        saved_permissions = json.loads(PLUGIN_PERMISSIONS_FILE.read_text(encoding="utf-8"))
        if isinstance(saved_permissions, dict):
            runtime["permissions"].policy.update(saved_permissions)
except (OSError, ValueError, TypeError):
    logging.getLogger("nova.api").exception("Could not load local plugin permission overrides.")



@app.middleware("http")
async def require_local_token(request: Request, call_next):
    # CORS preflight has no Authorization header and must be answered by CORSMiddleware.
    if API_TOKEN and request.method != "OPTIONS":
        supplied = request.headers.get("authorization", "")
        expected = f"Bearer {API_TOKEN}"
        if not secrets.compare_digest(supplied, expected):
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=401, content={"detail": "Unauthorized local NOVA client"})
    return await call_next(request)


def _system_metrics() -> dict:
    result: dict[str, object] = {"ram_used_mb": None, "ram_total_mb": None, "ram_percent": None, "vram_used_mb": None, "vram_total_mb": None}
    try:
        import psutil
        memory = psutil.virtual_memory()
        result.update(
            ram_used_mb=round(memory.used / 1024 / 1024),
            ram_total_mb=round(memory.total / 1024 / 1024),
            ram_percent=memory.percent,
        )
    except Exception:
        pass
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5, check=True, creationflags=flags,
        )
        first = proc.stdout.strip().splitlines()[0].split(",")
        result["vram_used_mb"] = int(first[0].strip())
        result["vram_total_mb"] = int(first[1].strip())
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    return result


@app.get("/api/health")
def health():
    # Process readiness must not depend on Ollama being installed or running.
    # Model discovery is deliberately served by /api/status and /api/models.
    return {"ok": True, "service": "nova-local-api", "ollama": "not_checked"}


@app.get("/api/models")
def models():
    try:
        installed = runtime["client"].list_models()
    except Exception as exc:
        raise HTTPException(503, str(exc)) from exc
    configured = runtime["config"].model_roles
    return {
        "installed": installed,
        "configured": configured,
        "active": runtime["models"].active_model,
        "availability": {role: model in installed for role, model in configured.items()},
    }


@app.patch("/api/models/roles")
def patch_model_roles(body: ModelRolesPatch):
    requested = body.model_dump(exclude_none=True)
    if not requested:
        raise HTTPException(400, "At least one model role must be selected")
    try:
        installed = runtime["client"].list_models()
    except Exception as exc:
        raise HTTPException(503, f"Ollama is unavailable: {exc}") from exc
    missing = {role: model for role, model in requested.items() if model not in installed}
    if missing:
        details = ", ".join(f"{role}={model}" for role, model in missing.items())
        raise HTTPException(400, f"Only already-installed Ollama tags may be selected: {details}")
    runtime["config"].model_roles.update(requested)
    runtime["models"].model_roles.update(requested)
    _save_local_settings()
    logging.getLogger("nova.api").info("Updated user-selected model roles: %s", requested)
    return {
        "configured": dict(runtime["config"].model_roles),
        "active_model": runtime["models"].active_model,
    }


@app.get("/api/status")
def status():
    try:
        names = runtime["client"].list_models()
        connected, error = True, None
    except Exception as exc:
        names, connected, error = [], False, str(exc)
    configured = runtime["config"].model_roles
    return {
        "ollama_connected": connected,
        "ollama_error": error,
        "models": names,
        "configured_models": configured,
        "model_availability": {role: model in names for role, model in configured.items()},
        "active_model": runtime["models"].active_model,
        "plugins": runtime["plugins"],
        "tools": runtime["registry"].list_tools(),
        "system": _system_metrics(),
    }


@app.get("/api/settings")
def get_settings():
    settings = runtime["config"].settings
    options = settings.get("ollama_options", {})
    return {
        "context_messages": int(settings.get("context_messages", 16)),
        "num_ctx": int(options.get("num_ctx", 4096)),
        "num_predict": int(options.get("num_predict", 1024)),
        "data_dir": str(DATA_DIR),
        "log_file": str(DATA_DIR / "logs" / "nova.log"),
    }


@app.patch("/api/settings")
def patch_settings(body: SettingsPatch):
    settings = runtime["config"].settings
    options = settings.setdefault("ollama_options", {})
    if body.context_messages is not None:
        settings["context_messages"] = body.context_messages
    if body.num_ctx is not None:
        options["num_ctx"] = body.num_ctx
        runtime["models"].options["num_ctx"] = body.num_ctx
    if body.num_predict is not None:
        options["num_predict"] = body.num_predict
        runtime["models"].options["num_predict"] = body.num_predict
    _save_local_settings()
    logging.getLogger("nova.api").info("Updated local user settings: %s", body.model_dump(exclude_none=True))
    return get_settings()


@app.get("/api/logs")
def logs():
    path = DATA_DIR / "logs" / "nova.log"
    if not path.is_file():
        return {"lines": [], "available": False}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        return {"lines": lines, "available": True}
    except OSError as exc:
        raise HTTPException(500, f"Could not read NOVA log: {exc}") from exc


@app.get("/api/conversations")
def conversations():
    return store.list_conversations()


@app.post("/api/conversations")
def create_conversation(body: ConversationCreate):
    return store.create_conversation(body.title)


@app.patch("/api/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, body: RenameBody):
    try:
        store.rename_conversation(conversation_id, body.title)
        return {"ok": True}
    except KeyError as exc:
        raise HTTPException(404, "Conversation not found") from exc


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str):
    store.delete_conversation(conversation_id)
    return {"ok": True}


@app.get("/api/conversations/{conversation_id}/messages")
def messages(conversation_id: str):
    try:
        return store.get_messages(conversation_id)
    except KeyError as exc:
        raise HTTPException(404, "Conversation not found") from exc


def friendly_generation_error(message: str) -> str:
    """Turn common Ollama context-limit errors into actionable local guidance."""
    lowered = message.lower()
    context_markers = (
        "context length", "context window", "maximum context", "num_ctx",
        "prompt is too long", "input length", "too many tokens", "context size",
    )
    if any(marker in lowered for marker in context_markers):
        configured = int(runtime["config"].settings.get("ollama_options", {}).get("num_ctx", 4096))
        return (
            f"محدودیت Context مدل پر شده است (num_ctx فعلی: {configured}). "
            "از تنظیمات NOVA مقدار Context Length را کاهش دهید یا گفتگو را در یک گفتگوی تازه ادامه دهید. "
            "مقدار بالاتر به حافظهٔ RAM/VRAM بیشتری نیاز دارد."
        )
    return message


def compact_history(items, limit):
    # This is intentionally a conservative character-budget approximation, not an exact tokenizer.
    tail = items[-limit:]
    budget = max(2048, int(runtime["config"].settings.get("ollama_options", {}).get("num_ctx", 4096)) * 3)
    kept, used = [], 0
    for item in reversed(tail):
        size = len(item["content"])
        if kept and used + size > budget:
            break
        kept.append({"role": item["role"], "content": item["content"]})
        used += size
    return list(reversed(kept))


@app.post("/api/chat/stream")
def chat_stream(body: ChatBody):
    if body.model_mode not in ("auto", "planner", "executor"):
        raise HTTPException(400, "model_mode must be auto, planner or executor")
    try:
        history = store.get_messages(body.conversation_id)
    except KeyError as exc:
        raise HTTPException(404, "Conversation not found") from exc
    limit = body.context_messages or int(runtime["config"].settings.get("context_messages", 16))
    prior = compact_history(history, limit)
    store.add_message(body.conversation_id, "user", body.message)
    context_text = "\n\n".join(f"{m['role'].upper()}: {m['content']}" for m in prior)
    prompt = (
        f"Conversation context (prior messages):\n{context_text}\n\nCurrent user message:\n{body.message}"
        if context_text else body.message
    )
    request_id = body.request_id or str(uuid.uuid4())
    cancel = threading.Event()
    with active_lock:
        active[request_id] = cancel

    def events():
        full, meta = [], {}
        assistant_persisted = False
        try:
            for event in runtime["router"].stream(prompt, model_mode=body.model_mode, cancel_event=cancel):
                if event["type"] == "meta":
                    meta.update(event)
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                elif event["type"] == "token":
                    full.append(event["content"])
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                elif event["type"] == "error":
                    event = {**event, "message": friendly_generation_error(str(event.get("message", "Unknown generation error")))}
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                else:
                    content = "".join(full)
                    store.add_message(body.conversation_id, "assistant", content, meta.get("model"), meta.get("route"))
                    assistant_persisted = True
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        except Exception as exc:
            logging.getLogger("nova.api").exception("Streaming response failed")
            error_event = {"type": "error", "message": str(exc)}
            yield "data: " + json.dumps(error_event, ensure_ascii=False) + "\n\n"
        finally:
            with active_lock:
                active.pop(request_id, None)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-NOVA-Request-ID": request_id},
    )


@app.post("/api/chat/stop/{request_id}")
def stop_chat(request_id: str):
    with active_lock:
        event = active.get(request_id)
    if event is None:
        return {"stopped": False, "reason": "request_not_found"}
    event.set()
    return {"stopped": True}



def _mcp_server_manager():
    plugin = runtime["plugin_manager"].instances.get("nova.mcp.manager")
    manager = getattr(plugin, "manager", None) if plugin else None
    if manager is None:
        raise HTTPException(503, "Enable the NOVA MCP Manager plugin first.")
    return manager


@app.get("/api/mcp/runtime")
def mcp_runtime():
    manager = _mcp_server_manager()
    python_runtime = getattr(manager, "base_python", None)
    return {
        "plugin_enabled": True,
        "data_dir": str(manager.data_dir),
        "sources_dir": str(manager.sources_dir),
        "private_python_runtime": str(python_runtime) if python_runtime else None,
        "python_runtime_available": bool(python_runtime and python_runtime.is_file()),
        "node_available": shutil.which("node") is not None,
        "server_count": len(manager.records),
    }


@app.get("/api/mcp/servers")
def mcp_servers():
    manager = _mcp_server_manager()
    return {"servers": manager.list_servers(), "tools": runtime["registry"].describe_tools()}


@app.get("/api/mcp/tools")
def mcp_tools():
    manager = _mcp_server_manager()
    return {"tools": manager.list_tools(), "registry": runtime["registry"].describe_tools()}


@app.post("/api/mcp/servers")
async def mcp_add_server(request: Request):
    manager = _mcp_server_manager()
    try:
        payload = await request.json()
        item = manager.add_server(payload)
        return {"server": item, "servers": manager.list_servers()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/mcp/servers/import-config")
async def mcp_import_config(request: Request):
    manager = _mcp_server_manager()
    try:
        payload = await request.json()
        added = manager.import_json_config(payload)
        return {"added": added, "servers": manager.list_servers()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mcp/servers/{server_id}/connect")
async def mcp_connect_server(server_id: str, request: Request):
    manager = _mcp_server_manager()
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or payload.get("confirmed") is not True:
            raise HTTPException(400, "Explicit user confirmation is required.")
        connected = await run_in_threadpool(manager.connect_server, server_id, True)
        return {"server": connected, "tools": runtime["registry"].describe_tools()}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mcp/servers/{server_id}/disconnect")
def mcp_disconnect_server(server_id: str):
    try:
        manager = _mcp_server_manager()
        result = manager.disconnect_server(server_id)
        return {"server": result, "tools": runtime["registry"].describe_tools()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mcp/servers/{server_id}/restart")
async def mcp_restart_server(server_id: str, request: Request):
    manager = _mcp_server_manager()
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or payload.get("confirmed") is not True:
            raise HTTPException(400, "Explicit user confirmation is required.")
        result = await run_in_threadpool(manager.restart_server, server_id, True)
        return {"server": result, "tools": runtime["registry"].describe_tools()}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mcp/servers/{server_id}/test")
def mcp_test_server(server_id: str):
    try:
        return _mcp_server_manager().test_server(server_id)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc



@app.patch("/api/mcp/servers/{server_id}/enabled")
async def mcp_set_enabled(server_id: str, request: Request):
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
            raise HTTPException(400, "enabled must be a boolean.")
        result = _mcp_server_manager().set_enabled(server_id, payload["enabled"])
        return {"server": result, "tools": runtime["registry"].describe_tools()}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.patch("/api/mcp/servers/{server_id}/autostart")
async def mcp_set_autostart(server_id: str, request: Request):
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
            raise HTTPException(400, "enabled must be a boolean.")
        result = _mcp_server_manager().set_autostart(server_id, payload["enabled"])
        return {"server": result}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/mcp/servers/{server_id}")
def mcp_delete_server(server_id: str):
    try:
        result = _mcp_server_manager().delete_server(server_id)
        return {"result": result, "servers": _mcp_server_manager().list_servers(),
                "tools": runtime["registry"].describe_tools()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/mcp/servers/{server_id}/logs")
def mcp_server_logs(server_id: str):
    try:
        return {"server_id": server_id, "lines": _mcp_server_manager().get_logs(server_id)}
    except Exception as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/mcp/servers/{server_id}/tools")
def mcp_server_tools(server_id: str):
    try:
        return {"server_id": server_id, "tools": _mcp_server_manager().list_tools(server_id)}
    except Exception as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/api/mcp/projects/import-zip")
async def mcp_import_project_zip(request: Request):
    payload = await request.body()
    if not payload or len(payload) > 100 * 1024 * 1024:
        raise HTTPException(413, "MCP project ZIP must be between 1 byte and 100 MB.")
    if not payload.startswith(b"PK"):
        raise HTTPException(400, "Upload must be a ZIP archive.")
    manager = _mcp_server_manager()
    temp_root = DATA_DIR / "mcp_uploads"
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_file = temp_root / (str(uuid.uuid4()) + ".zip")
    try:
        temp_file.write_bytes(payload)
        # Import is extraction and inspection only. It never starts the program or installs dependencies.
        return manager.import_zip(temp_file)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        temp_file.unlink(missing_ok=True)


@app.post("/api/mcp/projects/{source_id}/configure")
async def mcp_configure_imported_project(source_id: str, request: Request):
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("config"), dict):
            raise HTTPException(400, "Request must contain a server config object.")
        result = _mcp_server_manager().configure_imported_source(source_id, payload["config"])
        return {"server": result, "servers": _mcp_server_manager().list_servers()}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mcp/servers/{server_id}/install-dependencies")
async def mcp_install_server_dependencies(server_id: str, request: Request):
    manager = _mcp_server_manager()
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or payload.get("confirmed") is not True:
            raise HTTPException(400, "Explicit approval for dependency installation is required.")
        return await run_in_threadpool(manager.install_python_dependencies, server_id, True)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/plugins")
def plugins():
    manager = runtime["plugin_manager"]
    return {"plugins": manager.scan(), "tools": runtime["registry"].describe_tools(),
            "directories": [str(path) for path in manager.roots]}


@app.post("/api/plugins/refresh")
def refresh_plugins():
    manager = runtime["plugin_manager"]
    return {"plugins": manager.scan(), "tools": runtime["registry"].describe_tools()}


@app.post("/api/plugins/{plugin_id}/enable")
def enable_plugin(plugin_id: str):
    try:
        item = runtime["plugin_manager"].enable(plugin_id)
        return {"plugin": item, "tools": runtime["registry"].describe_tools()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/plugins/{plugin_id}/disable")
def disable_plugin(plugin_id: str):
    try:
        item = runtime["plugin_manager"].disable(plugin_id)
        return {"plugin": item, "tools": runtime["registry"].describe_tools()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/plugins/{plugin_id}")
def remove_plugin(plugin_id: str):
    try:
        runtime["plugin_manager"].remove(plugin_id)
        return {"ok": True, "plugins": runtime["plugin_manager"].scan()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/plugins/install")
async def install_plugin(request: Request):
    # Raw ZIP upload avoids adding a multipart dependency to the frozen backend.
    payload = await request.body()
    if not payload or len(payload) > 50 * 1024 * 1024:
        raise HTTPException(413, "ZIP must be between 1 byte and 50 MB")
    if not payload.startswith(b"PK"):
        raise HTTPException(400, "Upload must be a ZIP archive")
    temp_root = DATA_DIR / "plugin_uploads"
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_file = temp_root / (str(uuid.uuid4()) + ".zip")
    try:
        temp_file.write_bytes(payload)
        item = runtime["plugin_manager"].install_zip(temp_file)
        return {"plugin": item, "plugins": runtime["plugin_manager"].list()}
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        temp_file.unlink(missing_ok=True)


@app.get("/api/plugins/permissions")
def plugin_permissions():
    return {"capabilities": runtime["permissions"].policy}


@app.patch("/api/plugins/permissions/{capability}")
def patch_plugin_permission(capability: str, body: PluginCapabilityPatch):
    allowed_names = {"filesystem.read", "filesystem.write", "network.access",
                     "process.execute", "user_data.access", "nova.tools", "system.info"}
    if capability not in allowed_names:
        raise HTTPException(404, "Unknown plugin capability")
    # Keep confirmations mandatory for capabilities that can expose or alter user resources.
    must_confirm = capability != "system.info" or body.allowed
    rule = {"allowed": body.allowed, "require_confirmation": bool(body.require_confirmation or must_confirm),
            "reason": f"User-managed NOVA plugin capability: {capability}"}
    runtime["permissions"].policy[capability] = rule
    PLUGIN_PERMISSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = PLUGIN_PERMISSIONS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(runtime["permissions"].policy, indent=2), encoding="utf-8")
    temporary.replace(PLUGIN_PERMISSIONS_FILE)
    return {"capability": capability, "rule": rule}


@app.post("/api/plugins/open-folder")
def open_plugin_folder():
    paths = runtime["plugin_manager"].roots
    target = paths[0]
    try:
        if os.name == "nt":
            os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as exc:
        raise HTTPException(500, f"Could not open plugin directory: {exc}") from exc
    return {"ok": True, "path": str(target)}


@app.post("/api/shutdown")
def shutdown_runtime():
    """Best-effort orderly shutdown requested by the trusted Tauri host."""
    with active_lock:
        requests = list(active.values())
    for cancel in requests:
        cancel.set()
    runtime["tasks"].shutdown()
    for plugin_id, instance in list(runtime["plugin_manager"].instances.items()):
        stop = getattr(instance, "shutdown", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                logging.getLogger("nova.api").exception("Plugin shutdown failed: %s", plugin_id)
    runtime["models"].shutdown()
    logging.getLogger("nova.api").info("Tauri host requested orderly NOVA shutdown.")
    return {"ok": True}


@app.get("/api/permissions/pending")
def pending_permissions():
    return {"pending": permission_broker.list_pending()}


@app.post("/api/permissions/{request_id}/decision")
def decide_permission(request_id: str, body: PermissionDecision):
    if not permission_broker.decide(request_id, body.approved):
        raise HTTPException(404, "Permission request not found or already decided")
    logging.getLogger("nova.api").info(
        "User %s permission %s", "approved" if body.approved else "denied", request_id
    )
    return {"ok": True, "approved": body.approved}


@app.get("/api/memory")
def memory_overview():
    try:
        count = len(store.list_conversations())
    except Exception:
        count = 0
    return {
        "backend": "sqlite",
        "path": str(store.path),
        "conversations": count,
        "short_term": "bounded request context",
        "long_term": "conversation history",
    }


@app.on_event("shutdown")
def shutdown():
    runtime["tasks"].shutdown()
    for plugin_id, instance in list(runtime["plugin_manager"].instances.items()):
        stop = getattr(instance, "shutdown", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                logging.getLogger("nova.api").exception("Plugin shutdown failed: %s", plugin_id)
    runtime["models"].shutdown()
