# NOVA AI — Windows Desktop

NOVA is a local-first AI desktop assistant for Windows 11. The desktop shell is **Tauri 2**, the UI is **React + TypeScript + Vite + Tailwind CSS 4**, and the existing Python core remains the real inference and orchestration backend.

The release is designed to open as a normal Windows application. The user does not open a browser, terminal, PowerShell window, or manually start a localhost service. Tauri launches the hidden Python sidecar, allocates a temporary loopback port and bearer token, waits for the API process health endpoint (which does not require Ollama), then supplies those connection details to the React UI through Tauri IPC. The local API binds only to `127.0.0.1` and rejects requests without that per-launch token.

## What is connected to the existing NOVA core

- `core/router.py`: planner → coder/tool routing; deterministic coding-intent backstop; manual model mode; selected model and reason in stream metadata/logs; controlled fallback when a configured model is not installed or an executor fails before emitting any token.
- `core/model_manager.py`: one configured role model at a time; attempts to unload before switching; a conservative RAM/VRAM preflight based on the Ollama model size, available system RAM and (when available) `nvidia-smi`.
- `core/ollama_client.py`: the existing Ollama HTTP client and NDJSON streaming, with model-size lookup for the resource check.
- `core/planner.py` and `core/executor.py`: preserved as the main reasoning and coding roles.
- `core/conversation_store.py`: existing SQLite conversation/message persistence, redirected to the per-user writable data directory in the desktop build.
- `core/plugin_manager.py`, `core/tool_registry.py`, `core/permission_manager.py` and the existing adapter/interface structure are preserved.
- `api.py`: authenticated loopback HTTP/SSE transport, conversation operations, Ollama/model status, resource metrics, local settings, plugin/tool overview and log tail.

## Current configured Ollama tags

`configs/models.yaml` is unchanged for the existing role tags:

| Role | Configured tag | Purpose |
|---|---|---|
| `planner` | `qwen3.5:9b` | Conversation, analysis, planning and routing |
| `executor` | `qwen3-coder:30b` | Coding, code review and debugging tasks |

These are **configured values only**. NOVA checks `/api/tags` at runtime and reports whether the exact tag is installed. No Ollama models are included in the installer, fetched by the build workflow, or automatically downloaded to the user's computer. The user can assign any already-installed tag to either role in the Models page; those role overrides are stored in the user's local settings. The Ollama version and installed model tags on the target laptop have not been tested from this build environment.

The resource preflight is a conservative estimate, not a guarantee of inference success or a GPU allocator. It uses model file size as a proxy for runtime memory and combines currently available RAM and reported VRAM; actual quantization, KV cache, context, driver and Ollama offload behavior can differ. `qwen3-coder:30b` may be too demanding for a laptop with 8 GB VRAM and 16 GB RAM. Reduce `num_ctx` or select a smaller installed model if the preflight blocks the model or Ollama reports an allocation error. NOVA does not try to keep both role models loaded simultaneously.

**Figma interface reference:** [NOVA AI — Windows Desktop](https://www.figma.com/design/vuWurRLW4vcAOczztXxX6c).

## Desktop features implemented

- Persian-first RTL conversation UI, with English-compatible layout.
- Dark/light theme switch.
- Streaming Markdown, tables, code blocks, fenced code, and math rendering.
- Copy/reuse response, stop request, create/open/delete conversations.
- Auto / Planner / Coder model mode selector, plus manual assignment of any already-installed Ollama tag to the Planner or Coder role with per-user persistence.
- Actual responding model and route metadata on assistant replies.
- Ollama availability, installed/configured models and active model display.
- RAM metrics through `psutil`; NVIDIA VRAM metrics when `nvidia-smi` is available.
- Plugin and registered tool overview.
- Context-message, `num_ctx` and `num_predict` settings persisted per Windows user.
- Recent application log viewer.
- A real local SQLite conversation store.

The “Memory” page describes what is actually implemented: persistent conversation history and bounded request context. Semantic/embedding memory and automatic long-term summarization are **not implemented**. Plugin operations run in-process in the Python sidecar (not in an OS sandbox); permissions remain default-deny. For a capability that the owner explicitly enables with `require_confirmation: true`, the desktop UI shows a per-operation approval dialog with the tool, permission and reason. The backend waits for this decision (120-second timeout); denial or timeout fails closed. Approval applies only to that request and does not permanently grant the capability.

## Windows installation and daily use

1. Download `NOVA-Setup.exe` from the `NOVA-Windows-Installer` artifact of a successful **Build NOVA Windows Desktop** Actions run, or from the GitHub Release created for a `v*` tag.
2. Run the installer. It is configured for a current-user install and does not request administrator privileges by default.
3. Install and start Ollama separately. NOVA does not install Ollama or download models; in the Models page you can assign any tag already returned by Ollama to the Planner or Coder role. The default tags remain `qwen3.5:9b` and `qwen3-coder:30b` until you change them.
4. Launch **NOVA AI** from the installed application shortcut/Start menu. Tauri starts the hidden backend automatically; no browser, command prompt or manual local server is required.

User-writable state is stored below Tauri's app-local data directory for `ai.nova.desktop` (normally `%LOCALAPPDATA%\ai.nova.desktop`):

- `storage\nova.sqlite3` — conversation database.
- `logs\nova.log` — Python/backend log.
- `settings.local.json` — user overrides for Planner/Coder model tags, context length and generation settings.

The application installer and backend executable do not contain Ollama models.

## Build the Windows installer on GitHub Actions

The complete workflow is `.github/workflows/build-windows.yml`.

- Trigger: push to `main`, push of a `v*` tag, or manual `workflow_dispatch`.
- Runner: `windows-latest`.
- Installs Python 3.11, Node.js 22, stable Rust/MSVC target and NSIS.
- Installs Python and frontend dependencies, runs Python compile/tests, builds the PyInstaller one-file backend sidecar, runs an authenticated sidecar health smoke test without requiring Ollama, then invokes Tauri 2 to build an NSIS installer.
- Stages the installer as `dist/NOVA-Setup.exe` and uploads it as `NOVA-Windows-Installer` using `actions/upload-artifact@v4`.
- On a `v*` tag it also publishes the same installer to GitHub Releases. No custom secret is required for the standard artifact; tag releases use the workflow's `contents: write` permission.
- No Ollama process or model is required on the runner.

### Run it manually

1. Put the **contents** of this project directory (`README.md`, `main.py`, `.github/`, `frontend/`, `src-tauri/`, etc.) at the **root** of a GitHub repository. Do not put the workflow one directory below the repository root.
2. Open the repository's **Actions** tab.
3. Choose **Build NOVA Windows Desktop** and select **Run workflow**.
4. When the run succeeds, open its summary and download `NOVA-Windows-Installer` from **Artifacts**.
5. The artifact contains `NOVA-Setup.exe`.

The connected repository `sanins9111-stack/nova-ai` was inspected during preparation. Its current default branch contains a small debugging/configuration mirror and does **not** contain the complete source tree from the uploaded ZIP at the repository root. For that reason this delivery does not overwrite that repository or install a workflow into the mirror where it would not have the source required to build. Push the complete project contents from this ZIP to the repository root (or use a dedicated repository) before running Actions.

### Tag release

After the complete project is committed and pushed, create and push a tag such as `v0.3.0`. The workflow will build the installer and publish `NOVA-Setup.exe` to a GitHub Release for that tag.

## Local development (not required for the release build)

The heavy production build is intended for GitHub Actions. A developer checkout can run the web UI in Vite for UI work, but the development API must be started separately. The packaged Tauri executable does not need a developer to open a terminal.

Python:

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
# Development-only local API for the Vite UI:
python -m uvicorn api:app --host 127.0.0.1 --port 8765
```

Frontend:

```powershell
cd frontend
npm install
npm run build
```

For Tauri development, build the backend binary with PyInstaller first and place it at `src-tauri/binaries/nova-backend-x86_64-pc-windows-msvc.exe`; then run `npm run tauri:dev` from `frontend`. The Windows CI workflow performs these steps automatically.

## Tests and verification status

- Python syntax compilation: tested in this environment.
- Python unit/API tests: **40 passed** (including router selection and bidirectional fallback, model resource guard, SQLite conversation operations, API bearer-token checks, orderly shutdown, persisted/live context settings, bounded Ollama metadata timeouts and context-limit messaging).
- Python sidecar entrypoint smoke: launched `desktop_backend.py`, verified authenticated `/api/health`, a 401 for unauthenticated access, and the token-protected orderly-shutdown endpoint without requiring Ollama. This did not execute a PyInstaller-built EXE.
- Real Ollama model discovery/inference: **not tested**; this environment cannot access the user's local Ollama installation.
- Frontend package installation/build: attempted, but package installation timed out in this environment; `vite build` is therefore **not confirmed** here.
- Rust/Tauri compile and NSIS packaging: not run here.
- GitHub Actions workflow: authored and statically reviewed, but not triggered. The connected `nova-ai` repository does not yet contain this complete source at its root.
- Windows EXE: **not built or verified yet**. No installer is included in this source ZIP.

## Project map

```text
NOVA_AI/
├── .github/workflows/       # Windows release build + tests
├── adapters/               # optional adapter packages
├── core/                   # Router, Planner, Executor, Ollama, models, plugins, SQLite
├── configs/                # actual role tags, settings and permission policy
├── frontend/               # React + TypeScript + Vite + Tailwind
├── interfaces/             # model/plugin/tool/adapter contracts
├── plugins/                # example plugin
├── schemas/                # plugin manifest schema
├── src-tauri/              # Tauri 2 host, shell sidecar, NSIS config, icons
├── tests/                  # backend/router/API tests
├── api.py                  # actual local API/SSE backend
├── desktop_backend.py      # PyInstaller sidecar entry point
└── nova-backend.spec        # Python sidecar packaging manifest
```

See `docs/INSTALL_WINDOWS.md`, `docs/ARCHITECTURE_DESKTOP.md`, `docs/CHANGES.md`, `docs/REMOVED_FILES.md` and `docs/TEST_REPORT.md` for detailed notes.
