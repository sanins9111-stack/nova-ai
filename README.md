# NOVA AI

NOVA AI is a modular local-assistant scaffold designed for Windows 11, Python and a local Ollama server.

## Project contents

The complete starter bundle is delivered as **NOVA_AI_Modular_Core.zip** in the accompanying ChatGPT response. It contains the runnable source tree, configuration, PowerShell scripts, documentation, tests, and adapter placeholders.

The `NOVA_AI/` folder in this repository is a debugging index/configuration mirror for the delivered bundle. The binary ZIP itself has not been committed to this Git repository.

## Implemented in the delivered bundle

- Ollama HTTP client using the local API.
- Configurable Planner and Executor model roles.
- Serialized model access and model unloading on role switches.
- Planner → Coder/tool → Planner orchestration.
- Manifest-based plugin loading and tool registry.
- Default-deny permission checks with interactive confirmation.
- CLI, structured logging, unit tests, Windows setup scripts and docs.

## Intentionally not implemented

GUI, image/video generation, PDF/Word/PowerPoint engines, browser automation, desktop control, search/research engines, persistent memory, data-analysis engines and 3D/CAD generation are adapter placeholders only.

## Quick links

- [Debugging index](NOVA_AI/README.md)
- [Project file inventory](NOVA_AI/PROJECT_FILES.txt)
