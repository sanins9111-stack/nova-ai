"""Static project inspection; never executes files from the selected project."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path

SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", "build", "dist", "target"}
MAX_FILES = 2500

def read_text(path: Path, limit: int = 262144) -> str:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""

def read_json(path: Path) -> dict:
    try:
        data = json.loads(read_text(path))
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}

class ProjectAnalyzer:
    def analyze(self, folder: str | Path) -> dict:
        root = Path(folder).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Selected path is not a directory")
        paths = []
        for current, dirs, names in os.walk(root, followlinks=False):
            base = Path(current)
            dirs[:] = [d for d in dirs if d not in SKIP and not (base / d).is_symlink()]
            for name in names:
                item = base / name
                if not item.is_symlink():
                    paths.append(item)
                if len(paths) >= MAX_FILES:
                    break
            if len(paths) >= MAX_FILES:
                break
        rel = {p.relative_to(root).as_posix(): p for p in paths}
        names = set(rel)
        basenames = {Path(n).name.lower() for n in names}
        exts = {p.suffix.lower() for p in paths}
        tech = set()
        if ".py" in exts or {"requirements.txt", "pyproject.toml"} & basenames:
            tech.add("Python")
        package_path = next((p for n, p in rel.items() if Path(n).name.lower() == "package.json"), None)
        package = read_json(package_path) if package_path else {}
        if package_path or {"package-lock.json", "pnpm-lock.yaml", "yarn.lock"} & basenames:
            tech.update({"JavaScript", "Node.js"})
            if "typescript" in (package.get("devDependencies") or {}) or ".ts" in " ".join(names):
                tech.add("TypeScript")
        if "Dockerfile" in names or {"docker-compose.yml", "compose.yaml", "compose.yml"} & basenames:
            tech.add("Docker")
        openapi = [n for n in names if Path(n).name.lower().startswith(("openapi", "swagger")) and Path(n).suffix.lower() in {".json", ".yaml", ".yml"}][:20]
        if openapi:
            tech.add("REST API")
        mcp = [n for n in names if "mcp" in n.lower() and Path(n).suffix.lower() in {".json", ".yaml", ".yml", ".toml"}][:20]
        if mcp or any("mcp" in n.lower() for n in names):
            tech.add("MCP Server")
        if any(Path(n).suffix.lower() in {".exe", ".msi", ".bat", ".cmd", ".sh"} for n in names):
            tech.add("CLI / Executable")
        readme_path = next((p for n, p in rel.items() if Path(n).name.lower() in {"readme.md", "readme.txt", "readme.rst"}), None)
        description = "No project description found in README."
        if readme_path:
            for line in read_text(readme_path, 100000).splitlines():
                line = line.strip().lstrip("#").strip()
                if line and not line.startswith(("![", "[![")):
                    description = line[:320]
                    break
        pydeps = []
        for n, p in rel.items():
            if Path(n).name.lower() == "requirements.txt":
                pydeps.extend(x.strip()[:160] for x in read_text(p).splitlines() if x.strip() and not x.lstrip().startswith(("#", "-")))
        nodedeps = sorted(set(list((package.get("dependencies") or {}).keys()) + list((package.get("devDependencies") or {}).keys())))[:100]
        manifest_path = next((p for n, p in rel.items() if Path(n).name.lower() in {"plugin.json", "plugin.yaml", "plugin.yml"}), None)
        manifest = {}
        manifest_error = None
        if manifest_path:
            try:
                if manifest_path.suffix.lower() == ".json":
                    value = json.loads(read_text(manifest_path))
                else:
                    import yaml
                    value = yaml.safe_load(read_text(manifest_path))
                if isinstance(value, dict):
                    manifest = value
                else:
                    manifest_error = "Manifest root must be an object"
            except Exception as exc:
                manifest_error = str(exc)
        native = bool(manifest and not manifest_error and manifest.get("entrypoint"))
        ai_names = {"torch", "transformers", "ollama", "openai", "anthropic", "diffusers", "tensorflow", "onnxruntime"}
        ai_deps = sorted(ai_names.intersection({x.lower().split("=")[0].split("[")[0] for x in pydeps} | {x.lower() for x in nodedeps}))
        model_files = [n for n in names if Path(n).suffix.lower() in {".gguf", ".safetensors", ".onnx", ".pt", ".pth"}][:20]
        if native:
            kind, compatibility = "nova_plugin", "native_candidate"
            reason = "NOVA plugin manifest found; validate declared contract and permissions before enabling."
        elif mcp:
            kind, compatibility = "mcp", "manual_adapter_required"
            reason = "MCP markers found; transport and tools require explicit protocol verification."
        elif openapi:
            kind, compatibility = "rest", "manual_adapter_required"
            reason = "OpenAPI documentation found; authentication and endpoint schemas need configuration and tests."
        elif "Python" in tech:
            kind, compatibility = "python", "analysis_only"
            reason = "Python project detected, but no verified NOVA tool contract was found."
        elif "Node.js" in tech or "CLI / Executable" in tech:
            kind, compatibility = "cli", "analysis_only"
            reason = "Potential CLI detected; unknown commands are never launched automatically."
        else:
            kind, compatibility = "manual", "analysis_only"
            reason = "No standard integration interface detected."
        plugin_tools = manifest.get("tools", []) if isinstance(manifest.get("tools", []), list) else []
        identifier = hashlib.sha256(str(root).casefold().encode()).hexdigest()[:20]
        return {
            "id": identifier, "name": root.name, "path": str(root), "description": description,
            "technologies": sorted(tech),
            "project_files": {
                "readme": str(readme_path.relative_to(root)) if readme_path else None,
                "configs": [n for n in names if Path(n).suffix.lower() in {".json", ".yaml", ".yml", ".toml", ".ini"}][:100],
                "requirements": [n for n in names if Path(n).name.lower() in {"requirements.txt", "pyproject.toml", "package.json"}],
                "openapi": openapi, "mcp": mcp,
                "entrypoints": [n for n in names if Path(n).name.lower() in {"main.py", "app.py", "server.py", "index.js", "index.ts", "cli.py"}][:30],
            },
            "dependencies": {"python": sorted(set(pydeps))[:100], "node": nodedeps},
            "interfaces": {"rest_api": bool(openapi), "mcp": bool(mcp), "cli": "CLI / Executable" in tech or "Node.js" in tech, "native_nova_plugin": native, "docker": "Docker" in tech},
            "ai": {"assessment": "likely_internal_ai" if ai_deps or model_files else "not_detected_from_static_scan", "dependency_markers": ai_deps, "model_files": model_files},
            "native_manifest": manifest, "native_manifest_error": manifest_error, "tool_contracts": plugin_tools[:100],
            "connection": {"kind": kind, "compatibility": compatibility, "reason": reason},
            "recommended_permissions": [],
            "scan": {"files_examined": len(paths), "truncated": len(paths) >= MAX_FILES, "executed_project_code": False},
        }
