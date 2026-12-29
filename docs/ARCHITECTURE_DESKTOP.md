# NOVA Desktop Architecture

```text
Windows 11
┌──────────────────────────────────────────────────────────┐
│ Tauri 2 host                                              │
│  ├─ creates per-launch random token                       │
│  ├─ chooses an ephemeral 127.0.0.1 TCP port               │
│  ├─ starts the PyInstaller one-file sidecar               │
│  ├─ waits for /api/health with bearer authentication      │
│  └─ terminates the child/process group on exit            │
│                                                          │
│ WebView2: React + TypeScript + Vite + Tailwind CSS 4      │
│       │ Tauri IPC: get_backend_config                     │
│       │ HTTP + SSE, Authorization: Bearer <ephemeral>     │
└───────┼──────────────────────────────────────────────────┘
        ▼ loopback only
┌──────────────────────────────────────────────────────────┐
│ PyInstaller sidecar: desktop_backend.py → Uvicorn/FastAPI │
│  ├─ authenticated local API                               │
│  ├─ SQLite conversation history                           │
│  ├─ status/settings/log endpoints                         │
│  └─ runtime assembled by main.build_runtime               │
│                                                          │
│ NOVA core                                                 │
│  Planner → Router → Executor / Tool Registry              │
│                 │                                        │
│                 └── ModelManager (exclusive role switch)  │
│                         │                                │
│                      Ollama                               │
│                 qwen3.5:9b / qwen3-coder:30b              │
│                                                          │
│ Plugin Manager → manifest validation → permissions       │
└──────────────────────────────────────────────────────────┘
```

## Transport boundary

The original backend remains the owner of model execution, planning, tool selection and persistence. FastAPI is an adapter, not a new inference core. The WebView receives the dynamic API URL and short-lived token through the Tauri command `get_backend_config`; it does not use a fixed port in production. The API binds exclusively to loopback and checks the bearer token with constant-time comparison. CORS is restricted to the Vite development origin and Tauri WebView origins.

The token is randomly regenerated for each desktop launch. It remains in host process memory and the active WebView context only. `/api/health` is a liveness/readiness check for the API process only and deliberately does not call Ollama, so desktop startup and the CI sidecar smoke test do not depend on Ollama. `/api/status` and `/api/models` perform installed-tag discovery using a short API timeout. This is local-process authentication, not an OS-level sandbox: any code executing with the user's account can still have local-user privileges.

## Backend lifecycle

The Tauri host starts the packaged `binaries/nova-backend-<target-triple>.exe` sidecar before the interface is loaded. It passes the selected port and user data directory through command-line arguments/environment. The sidecar runs a single Uvicorn process. Tauri's shell plugin tracks its child process; the Rust host retains a `CommandChild` and explicitly kills the process group when the app exits. On an orderly Uvicorn shutdown, the Python API calls `TaskManager.shutdown()` and `ModelManager.shutdown()`; the Tauri host also owns and terminates the child/process group on application exit. Before killing it, the host sends a token-authenticated local shutdown request; the API cancels active request events and attempts to unload the active Ollama model. The host still kills the process group if this best-effort cleanup does not return within its socket timeout.

`api.py` uses bundled, read-only application resources for `configs/`, plugin packages and schemas. Mutable database, log and user setting files live below `app_local_data_dir()` so they are not written into the installation directory or PyInstaller's temporary extraction directory.

## Model selection

- `auto`: Planner classifies the request, while a deterministic coding-intent rule catches common code requests if the planner returns `answer`; `code` then targets Executor. Tool routes remain governed by the real Tool Registry.
- `planner`: manually uses the main model.
- `executor`: manually uses the coding model.
- The Models page can assign any exact already-installed Ollama tag to `planner` or `executor`. Overrides are stored per user and applied to both the Router and ModelManager; the API rejects tags not returned by `/api/tags`.
- Exact installed tags are queried using Ollama `/api/tags`. If a role is missing, NOVA attempts a controlled fallback to the other installed role and reports the actual role/model in metadata. If the Executor errors before its first output token, the stream may fall back to Planner. It does not splice two model answers after partial output has been emitted.
- ModelManager serializes inference and unloads the previous model before switching. RAM/VRAM preflight is a heuristic based on model tag file size, not a measurement of actual Ollama KV cache or memory placement.

## Context and persistence

Conversation history is stored in SQLite. The context builder keeps a bounded tail of prior messages and applies a character-budget approximation derived from `num_ctx`. It is not a tokenizer and should not be described as exact token accounting. The UI can persist context message count, `num_ctx` and `num_predict` under the user's data directory.

## Plugins and permissions

The current standard is already represented by `schemas/plugin-manifest.schema.json` and `interfaces/plugin_interface.py` (`ToolDefinition`, `PluginContext`). `docs/plugin_contract.md` describes how they fit together. Plugins execute in-process, not in a separate sandbox. Permission policy is default-deny. If the owner explicitly enables a permission with `allowed: true` and `require_confirmation: true`, the `PermissionBroker` pauses the operation and sends a per-request approval prompt to the React UI. The UI shows the tool, permission and policy reason; a token-protected API returns allow/deny. Requests time out after 120 seconds and fail closed. Approval is not persisted as a permission grant.

## Future modularity

New capabilities should continue to enter through adapter/plugin interfaces and declared permissions rather than importing into Router directly. Image/video, office documents, search, data analysis, 3D and desktop automation are not marked as implemented merely because placeholder adapters exist.
