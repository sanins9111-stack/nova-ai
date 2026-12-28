# NOVA AI — Debugging Index

This directory is the repository-side debugging index for the starter bundle delivered with the ChatGPT conversation. The complete downloadable project archive is named `NOVA_AI_Modular_Core.zip`.

**Important repository status:** the complete binary archive/source tree has not been committed here. This folder contains a small, human-readable mirror of its configuration and debugging notes; do not treat it as a complete runnable checkout.

## Validated bundle

- 96 files in the ZIP archive.
- Python source compiled successfully with `compileall`.
- 9 unit tests passed using `python -m unittest discover -s tests -v`.
- Example plugin `example.echo` loaded successfully and registered in Tool Registry.
- ZIP archive integrity check passed.
- A live Ollama inference was not run from the build environment.

## Key architecture

`CLI → Router → Planner → (Executor | Tool Registry) → Planner final response`

The model role names are configurable. The model manager serializes requests and unloads the previous model before switching roles. Tool calls are gated by manifest declarations and central default-deny policies.

## Directory guide

See [PROJECT_FILES.txt](PROJECT_FILES.txt) for the full file inventory contained in the delivered ZIP. The complete installation and development instructions are in `README.md` at the root of the extracted ZIP.

## Local debugging workflow

1. Download `NOVA_AI_Modular_Core.zip` from the ChatGPT response.
2. Extract its `NOVA_AI/` folder into a local clone of this repository, replacing this index folder.
3. Create and activate a virtual environment, then install `requirements.txt`.
4. Run `python -m unittest discover -s tests -v`.
5. Run `python main.py doctor` and `python main.py plugins`.
6. Commit your local source tree to this repository when you are ready to sync it.

## Trust boundary

Python plugins are loaded into the NOVA process and are not sandboxed. Only trusted plugins should be enabled. System-sensitive capabilities are denied by default.
