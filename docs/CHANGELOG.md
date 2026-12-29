# NOVA AI — Change log

## Removed legacy Cherry Studio bridge
- `gateway.py` — removed; it implemented a Cherry Studio-specific OpenAI-compatible bridge and emitted a fake/non-token streaming response.
- `start_gateway.bat` — removed; it only launched the legacy bridge.
- Replaced with `api.py`, a first-party local FastAPI API with Ollama-backed NDJSON-to-SSE token streaming and SQLite conversation persistence.

No core, router, planner, executor, model-management, plugin, adapter, permission, or interface module was deleted.

## 0.3.0 — Windows Desktop packaging
- Added Tauri 2 shell, authenticated loopback FastAPI sidecar startup, per-user storage and Windows NSIS configuration.
- Added GitHub Actions Windows installer workflow and PyInstaller backend specification.
- Strengthened routing with coding-intent backstop, installed-tag discovery, reported fallback and a RAM/VRAM resource preflight.
- Added desktop settings/status/log views, conversation rename, and tool input/output schema validation.
- See `docs/CHANGES.md`, `docs/REMOVED_FILES.md` and `docs/TEST_REPORT.md` for the detailed change and verification state.
