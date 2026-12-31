"""Authenticated loopback API used by NOVA's Tauri desktop shell."""
from __future__ import annotations

import json
import logging
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from main import build_runtime
from core.conversation_store import ConversationStore
from core.permission_broker import PermissionBroker
from bridge.registry import BridgeRegistry
from bridge.web import fetch_public_page, validate_public_url
from core.tool_registry import _validate_contract

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("NOVA_DATA_DIR", str(ROOT))).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
permission_broker = PermissionBroker(timeout_seconds=120)
runtime = build_runtime(ROOT, confirmation_handler=permission_broker.confirm, data_dir=DATA_DIR)
shared_bridge_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "NOVA_AI" / "bridge"
bridge_registry = BridgeRegistry(DATA_DIR, logging.getLogger("nova.bridge"), shared_root=shared_bridge_root)
for _link in bridge_registry.list_links():
    if _link.get("native_manifest") and Path(_link.get("path", "")).is_dir():
        try:
            runtime["plugin_manager"].attach_external_directory(Path(_link["path"]))
        except Exception:
            logging.getLogger("nova.bridge").exception("Could not restore native plugin link %s", _link.get("id"))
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


class BridgePathBody(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class BridgeControllerPatch(BaseModel):
    controller_model: str | None = Field(default=None, max_length=128)

class WebLinkBody(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class WebSummarizeBody(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    title: str = Field(default="", max_length=300)
    text: str = Field(min_length=1, max_length=16000)


class BridgeTaskBody(BaseModel):
    request: str = Field(min_length=1, max_length=12000)


class BridgeExecuteBody(BaseModel):
    bridge_id: str = Field(min_length=1, max_length=64)
    tool_id: str = Field(min_length=1, max_length=160)
    arguments: dict[str, Any]


class BridgePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_id: str = Field(min_length=1, max_length=160)
    arguments: dict[str, Any]
    rationale: str = Field(min_length=1, max_length=1200)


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


@app.get("/api/bridge/status")
def bridge_status():
    models = []
    model_error = None
    if runtime["config"].settings.get("bridge_show_models", True):
        try:
            models = runtime["client"].list_models()
        except Exception as exc:
            # Bridge project discovery and link management work without Ollama.
            model_error = str(exc)
    plugin_states = runtime["plugin_manager"].scan()
    plugin_map = {entry["id"]: entry for entry in plugin_states}
    links = bridge_registry.list_links()
    for link in links:
        native_state = plugin_map.get(link.get("core_plugin_id"))
        link["core_status"] = native_state.get("status") if native_state else "not_registered"
        link["enabled"] = bool(native_state and native_state.get("status") == "active")
        link["core_error"] = native_state.get("error") if native_state else None
    return {
        "links": links,
        "adapters_dir": str(bridge_registry.adapters),
        "manifests_dir": str(bridge_registry.manifests),
        "registered_plugins": plugin_states,
        "available_models": models,
        "ollama_connected": model_error is None,
        "ollama_error": model_error,
    }


@app.post("/api/bridge/analyze")
def bridge_analyze(body: BridgePathBody):
    try:
        return bridge_registry.analyze(body.path)
    except Exception as exc:
        raise HTTPException(400, f"Project analysis failed: {exc}") from exc


@app.post("/api/bridge/link")
def bridge_link(body: BridgePathBody):
    try:
        analysis = bridge_registry.analyze(body.path)
        item = bridge_registry.link(body.path)
        if item.get("native_manifest"):
            try:
                runtime["plugin_manager"].attach_external_directory(Path(item["path"]))
            except Exception as exc:
                bridge_registry.unlink(item["id"])
                raise HTTPException(400, f"Native NOVA plugin validation failed: {exc}") from exc
        return {"link": item, "analysis": analysis, "plugins": runtime["plugin_manager"].scan()}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Could not link project: {exc}") from exc


@app.post("/api/bridge/{plugin_id}/enable")
def bridge_enable_native_plugin(plugin_id: str):
    item = next((x for x in bridge_registry.list_links() if x["id"] == plugin_id), None)
    if item is None:
        raise HTTPException(404, "Bridge link not found")
    if not item.get("native_manifest") or not item.get("core_plugin_id"):
        raise HTTPException(400, "Only a native NOVA plugin manifest can be enabled directly.")
    try:
        enabled = runtime["plugin_manager"].enable(item["core_plugin_id"])
        return {"ok": True, "plugin": enabled, "tools": runtime["registry"].describe_tools()}
    except Exception as exc:
        raise HTTPException(400, f"Native plugin could not be enabled: {exc}") from exc


@app.post("/api/bridge/{plugin_id}/disable")
def bridge_disable_native_plugin(plugin_id: str):
    item = next((x for x in bridge_registry.list_links() if x["id"] == plugin_id), None)
    if item is None:
        raise HTTPException(404, "Bridge link not found")
    if not item.get("native_manifest") or not item.get("core_plugin_id"):
        raise HTTPException(400, "This Bridge project is not a native NOVA plugin.")
    try:
        disabled = runtime["plugin_manager"].disable(item["core_plugin_id"])
        return {"ok": True, "plugin": disabled}
    except Exception as exc:
        raise HTTPException(400, f"Native plugin could not be disabled: {exc}") from exc


@app.post("/api/bridge/{plugin_id}/plan")
def bridge_plan(plugin_id: str, body: BridgeTaskBody):
    item = next((x for x in bridge_registry.list_links() if x["id"] == plugin_id), None)
    if item is None:
        raise HTTPException(404, "Bridge link not found")
    core_plugin_id = item.get("core_plugin_id")
    if not core_plugin_id or not item.get("native_manifest"):
        raise HTTPException(409, "This project has an adapter scaffold but no executable NOVA tool contract.")
    plugin_state = next((x for x in runtime["plugin_manager"].scan() if x["id"] == core_plugin_id), None)
    if not plugin_state or plugin_state.get("status") != "active":
        raise HTTPException(409, "Enable the reviewed native plugin before asking its controller to plan a task.")
    model = item.get("controller_model")
    if not model:
        raise HTTPException(400, "Choose an installed local controller model for this plugin first.")
    try:
        installed = runtime["client"].list_models()
    except Exception as exc:
        raise HTTPException(503, f"Ollama is unavailable: {exc}") from exc
    if model not in installed:
        raise HTTPException(400, "The selected controller model is no longer installed in Ollama.")
    available_tools = [tool for tool in runtime["registry"].describe_tools() if tool.get("plugin_id") == core_plugin_id]
    if not available_tools:
        raise HTTPException(409, "The enabled plugin has no registered tools.")
    prompt = (
        "Create a single-step execution plan for the user's request. Select exactly one tool_id "
        "from the supplied tools. Return a JSON object matching the response schema. Arguments "
        "must follow that tool's input_schema. Never invent a tool or argument. If the request "
        "cannot be handled by these tools, set tool_id to the literal NO_TOOL and explain why in rationale. "
        "Do not choose an unrelated tool.\n\n"
        f"User request:\n{body.request}\n\nAvailable tools:\n"
        + json.dumps(available_tools, ensure_ascii=False)
    )
    models = runtime["models"]
    with models._lock:
        previous = models.model_roles.get("bridge_controller")
        models.model_roles["bridge_controller"] = model
        try:
            raw = models.chat(
                "bridge_controller",
                [
                    {"role": "system", "content": "You are NOVA AI Controller. Produce only a valid structured tool plan from the provided tool definitions."},
                    {"role": "user", "content": prompt},
                ],
                response_format=BridgePlan.model_json_schema(),
            )
        except Exception as exc:
            raise HTTPException(502, f"Controller model could not create a valid plan: {exc}") from exc
        finally:
            if previous is None:
                models.model_roles.pop("bridge_controller", None)
            else:
                models.model_roles["bridge_controller"] = previous
    try:
        plan = BridgePlan.model_validate_json(raw)
    except Exception as exc:
        raise HTTPException(502, f"Controller returned invalid JSON: {exc}") from exc
    if plan.tool_id == "NO_TOOL":
        raise HTTPException(409, f"Controller could not map the request to an available tool: {plan.rationale}")
    selected = next((tool for tool in available_tools if tool["id"] == plan.tool_id), None)
    if selected is None:
        raise HTTPException(422, "Controller selected a tool that is not registered for this plugin.")
    try:
        _validate_contract(plan.arguments, selected.get("input_schema"), f"controller arguments for {plan.tool_id}")
    except Exception as exc:
        raise HTTPException(422, f"Controller arguments did not match the tool schema: {exc}") from exc
    return {
        "bridge_id": plugin_id,
        "plugin_id": core_plugin_id,
        "model": model,
        "tool_id": plan.tool_id,
        "arguments": plan.arguments,
        "rationale": plan.rationale,
        "requires_user_action": True,
    }


@app.post("/api/bridge/execute")
def bridge_execute(body: BridgeExecuteBody):
    item = next((x for x in bridge_registry.list_links() if x["id"] == body.bridge_id), None)
    if item is None:
        raise HTTPException(404, "Bridge link not found")
    if not item.get("native_manifest") or not item.get("core_plugin_id"):
        raise HTTPException(409, "No executable native NOVA plugin is linked.")
    plugin_id = item["core_plugin_id"]
    plugin_state = next((x for x in runtime["plugin_manager"].scan() if x["id"] == plugin_id), None)
    if not plugin_state or plugin_state.get("status") != "active":
        raise HTTPException(409, "Enable the plugin before executing its tools.")
    tool = next((t for t in runtime["registry"].describe_tools() if t["id"] == body.tool_id), None)
    if not tool or tool.get("plugin_id") != plugin_id:
        raise HTTPException(403, "Requested tool does not belong to this linked plugin.")
    try:
        result = runtime["registry"].execute(body.tool_id, body.arguments)
        return {"ok": True, "tool_id": body.tool_id, "result": result}
    except Exception as exc:
        raise HTTPException(400, f"Tool execution failed or permission was denied: {exc}") from exc


@app.post("/api/bridge/unlink/{plugin_id}")
def bridge_unlink(plugin_id: str):
    try:
        item = next((x for x in bridge_registry.list_links() if x["id"] == plugin_id), None)
        if item and item.get("native_manifest"):
            runtime["plugin_manager"].detach_external_directory(Path(item["path"]))
        result = bridge_registry.unlink(plugin_id)
        return {"ok": True, **result, "links": bridge_registry.list_links()}
    except KeyError as exc:
        raise HTTPException(404, "Bridge link not found") from exc
    except Exception as exc:
        raise HTTPException(400, f"Could not unlink project: {exc}") from exc


@app.patch("/api/bridge/{plugin_id}/controller")
def bridge_set_controller(plugin_id: str, body: BridgeControllerPatch):
    if body.controller_model:
        try:
            installed = runtime["client"].list_models()
        except Exception as exc:
            raise HTTPException(503, f"Ollama is unavailable: {exc}") from exc
        if body.controller_model not in installed:
            raise HTTPException(400, "Controller model must be an already-installed Ollama tag")
    try:
        item = bridge_registry.update_controller(plugin_id, body.controller_model)
        return {"link": item}
    except KeyError as exc:
        raise HTTPException(404, "Bridge link not found") from exc


@app.post("/api/web/fetch")
def web_fetch(body: WebLinkBody):
    try:
        return fetch_public_page(body.url)
    except Exception as exc:
        raise HTTPException(400, f"Could not fetch web link: {exc}") from exc


@app.post("/api/web/summarize")
def web_summarize(body: WebSummarizeBody):
    try:
        source_url = validate_public_url(body.url)
        prompt = (
            "Summarize only the source text supplied below. Do not invent facts, citations, "
            "dates, or claims absent from it. Separate key points from uncertainties. "
            "Respond in Persian unless the source is clearly written in another language.\n\n"
            f"Source title: {body.title}\nSource URL: {source_url}\n\n"
            f"Extracted page text:\n{body.text}"
        )
        summary = runtime["models"].chat(
            "planner",
            [
                {"role": "system", "content": "You are NOVA Web, a careful local research assistant. Use only the provided retrieved source text."},
                {"role": "user", "content": prompt},
            ],
        )
        return {"url": source_url, "title": body.title, "summary": summary, "model": runtime["models"].model_roles.get("planner")}
    except Exception as exc:
        raise HTTPException(503, f"Local summary could not be generated: {exc}") from exc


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
    runtime["models"].shutdown()
