"""External, manifest-driven NOVA plugin discovery and lifecycle."""
from __future__ import annotations
import hashlib, importlib.util, json, logging, os, re, shutil, sys, zipfile
from pathlib import Path, PurePosixPath
from typing import Any
import yaml
from core.exceptions import PluginError
from core.event_bus import EventBus
from core.tool_registry import ToolRegistry
from interfaces.plugin_interface import PluginContext

ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}$")
VER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
PERMISSIONS = {"filesystem.read","filesystem.write","network.access","process.execute","user_data.access","nova.tools","system.info"}

class PluginManager:
    """Python plugins run in-process with NOVA's OS identity; this is NOT a sandbox."""
    def __init__(self, *, root: Path, plugin_settings: dict[str,Any], tool_registry: ToolRegistry,
                 event_bus: EventBus, logger: logging.Logger|None=None):
        self.root=root.resolve(); self.settings=plugin_settings; self.registry=tool_registry
        self.events=event_bus; self.log=logger or logging.getLogger(__name__)
        self.enabled=dict(plugin_settings.get("enabled",{})); self.modules={}; self.states={}
        local=Path(os.getenv("LOCALAPPDATA",str(Path.home()/"AppData/Local")))
        self.state_path=local/"NOVA_AI"/"plugin_state.json"
        try:
            saved=json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(saved,dict) and isinstance(saved.get("enabled"),dict):
                self.enabled.update({str(k):bool(v) for k,v in saved["enabled"].items()})
        except (OSError,ValueError,TypeError):
            pass
        roots=[(local/"NOVA_AI"/"plugins").resolve()]
        for item in plugin_settings.get("plugin_dirs",["plugins"]):
            p=Path(str(item)).expanduser()
            roots.append((p if p.is_absolute() else self.root/p).resolve())
        executable_root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else self.root.parent
        roots.append((executable_root / "plugins").resolve())
        self.roots=list(dict.fromkeys(roots))
        self.external_path_file = local/"NOVA_AI"/"external_plugin_dirs.json"
        self.external_directories: list[Path] = []
        try:
            saved_external = json.loads(self.external_path_file.read_text(encoding="utf-8"))
            if isinstance(saved_external, list):
                for value in saved_external:
                    candidate = Path(str(value)).expanduser().resolve()
                    if candidate.is_dir() and candidate not in self.external_directories:
                        self.external_directories.append(candidate)
        except (OSError, ValueError, TypeError):
            pass
        for p in self.roots: p.mkdir(parents=True,exist_ok=True)

    def attach_external_directory(self, folder: Path) -> Path:
        """Register one exact external plugin folder; never copy, alter, or own it."""
        target = Path(folder).expanduser().resolve(strict=True)
        if not target.is_dir() or target.is_symlink():
            raise PluginError("External plugin path must be a real directory")
        manifest = self._manifest_path(target)
        if manifest is None:
            raise PluginError("This project has no NOVA plugin.json/plugin.yaml manifest")
        self._read(manifest)
        if target not in self.external_directories:
            self.external_directories.append(target)
            self.external_path_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.external_path_file.with_suffix(".tmp")
            temporary.write_text(json.dumps([str(p) for p in self.external_directories], indent=2), encoding="utf-8")
            temporary.replace(self.external_path_file)
        self.scan()
        return target

    def detach_external_directory(self, folder: Path) -> bool:
        """Remove only NOVA's reference to an external folder; preserve user files."""
        target = Path(folder).expanduser().resolve()
        if target not in self.external_directories:
            return False
        for pid, item in list(self.states.items()):
            if Path(item.get("path", "")).resolve() == target and pid in self.modules:
                self.disable(pid)
        self.external_directories.remove(target)
        self.external_path_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.external_path_file.with_suffix(".tmp")
        temporary.write_text(json.dumps([str(p) for p in self.external_directories], indent=2), encoding="utf-8")
        temporary.replace(self.external_path_file)
        self.scan()
        return True

    def _manifest_path(self, folder):
        return next((folder/n for n in ("plugin.json","plugin.yaml","plugin.yml") if (folder/n).is_file()),None)

    def _read(self,path):
        try:
            raw=path.read_text(encoding="utf-8")
            data=json.loads(raw) if path.suffix==".json" else yaml.safe_load(raw)
        except Exception as exc: raise PluginError(f"Invalid manifest: {exc}") from exc
        if not isinstance(data,dict): raise PluginError("Manifest must be an object")
        data.setdefault("tools",[]); data.setdefault("permissions",[]); data.setdefault("nova_version","*")
        for key in ("id","name","version","description","entrypoint","tools","permissions"):
            if key not in data: raise PluginError(f"Missing manifest field: {key}")
        if not ID_RE.fullmatch(str(data["id"])) or not VER_RE.fullmatch(str(data["version"])):
            raise PluginError("Invalid plugin id or semantic version")
        if not isinstance(data["tools"],list) or not isinstance(data["permissions"],list):
            raise PluginError("tools and permissions must be arrays")
        unknown=set(map(str,data["permissions"]))-PERMISSIONS
        if unknown: raise PluginError(f"Unknown permissions: {sorted(unknown)}")
        return data

    def scan(self):
        found={}
        candidates = [folder for base in self.roots for folder in (sorted(base.iterdir()) if base.is_dir() else [])]
        candidates.extend(self.external_directories)
        seen_paths = set()
        for folder in candidates:
            folder = Path(folder).resolve()
            if str(folder).casefold() in seen_paths or not folder.is_dir() or folder.name.startswith("."): continue
            seen_paths.add(str(folder).casefold())
            path=self._manifest_path(folder)
            if not path: continue
            try:
                m=self._read(path); pid=m["id"]
                if pid in found: raise PluginError("Duplicate plugin id")
                active=pid in self.modules
                found[pid]={"id":pid,"name":m["name"],"description":m["description"],
                    "version":m["version"],"nova_version":m["nova_version"],"path":str(folder),
                    "external": folder in self.external_directories,
                    "enabled":bool(self.enabled.get(pid,False) or active),
                    "status":"active" if active else ("ready" if self.enabled.get(pid,False) else "disabled"),
                    "tools":m["tools"],"permissions":m["permissions"],"error":None}
            except Exception as exc:
                found[folder.name]={"id":folder.name,"name":folder.name,"description":"",
                    "version":"","path":str(folder),"enabled":False,"status":"error",
                    "tools":[],"permissions":[],"error":str(exc)}
        for pid in set(self.modules)-set(found): self.disable(pid)
        self.states=found
        return self.list()

    def list(self): return [dict(v) for v in sorted(self.states.values(),key=lambda x:x["id"])]

    def _save_state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary=self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"enabled":self.enabled},indent=2),encoding="utf-8")
        temporary.replace(self.state_path)


    def load_enabled_plugins(self):
        self.scan(); loaded=[]
        for pid,item in list(self.states.items()):
            if self.enabled.get(pid,False):
                try: self.enable(pid); loaded.append(pid)
                except Exception as exc: item.update(status="error",error=str(exc),enabled=False); self.log.exception("Plugin load failed: %s",pid)
        return loaded

    def enable(self,pid):
        item=self.states.get(pid)
        if not item: self.scan(); item=self.states.get(pid)
        if not item or item["status"]=="error": raise PluginError("Plugin missing or invalid")
        if pid in self.modules: return dict(item)
        folder=Path(item["path"]).resolve(); m=self._read(self._manifest_path(folder))
        module_part,sep,factory_name=str(m["entrypoint"]).partition(":")
        entry=(folder/module_part).resolve()
        if not sep or not module_part.endswith(".py") or not entry.is_relative_to(folder) or not entry.is_file():
            raise PluginError("entrypoint must be a safe path like main.py:create_plugin")
        missing=[]
        for dep in m.get("dependencies",[]):
            name=re.split(r"[<>=!~;\[]",str(dep),maxsplit=1)[0].replace("-","_").strip()
            if name and importlib.util.find_spec(name) is None: missing.append(str(dep))
        if missing: raise PluginError("Dependencies unavailable in bundled NOVA runtime: "+", ".join(missing))
        module_name="nova_plugin_"+re.sub(r"\W","_",pid)+"_"+hashlib.sha1(pid.encode()).hexdigest()[:8]
        spec=importlib.util.spec_from_file_location(module_name,entry)
        if not spec or not spec.loader: raise PluginError("Could not load plugin entrypoint")
        module=importlib.util.module_from_spec(spec); sys.modules[module_name]=module
        try:
            spec.loader.exec_module(module)
            factory=getattr(module,factory_name,None)
            if not callable(factory): raise PluginError("Plugin factory is not callable")
            cfg=folder/"config.yaml"; config=yaml.safe_load(cfg.read_text(encoding="utf-8")) if cfg.is_file() else {}
            ctx=PluginContext(plugin_id=pid,logger=self.log,plugin_dir=folder,config=config or {},
                register_tool=lambda d:self.registry.register(d,declared_permissions=set(m["permissions"])))
            instance=factory(ctx); register=getattr(instance,"register",None)
            if not callable(register): raise PluginError("Plugin must implement register(context)")
            register(ctx)
            declared_ids = {str(tool.get("id")) for tool in m["tools"] if isinstance(tool, dict) and tool.get("id")}
            if declared_ids:
                actual_ids = {tool["id"] for tool in self.registry.describe_tools()
                              if tool.get("plugin_id") == pid}
                if actual_ids != declared_ids:
                    raise PluginError(f"Manifest tools do not match registered tools: declared={sorted(declared_ids)}, actual={sorted(actual_ids)}")
        except Exception as exc:
            self.registry.unregister_plugin(pid); sys.modules.pop(module_name,None)
            item.update(enabled=False,status="error",error=str(exc))
            self.enabled[pid]=False
            self._save_state()
            raise
        self.modules[pid]=module_name; self.enabled[pid]=True; self._save_state()
        item.update(enabled=True,status="active",error=None); self.events.publish("plugin.loaded",{"plugin_id":pid})
        return dict(item)

    def disable(self,pid):
        item=self.states.get(pid)
        if not item: raise PluginError("Plugin not found")
        self.registry.unregister_plugin(pid)
        name=self.modules.pop(pid,None)
        if name: sys.modules.pop(name,None)
        self.enabled[pid]=False; self._save_state(); item.update(enabled=False,status="disabled")
        return dict(item)

    def install_zip(self,archive:Path):
        if archive.stat().st_size>50*1024*1024: raise PluginError("ZIP exceeds 50 MB")
        stage=self.roots[0]/".staging"; shutil.rmtree(stage,ignore_errors=True); stage.mkdir()
        try:
            with zipfile.ZipFile(archive) as z:
                members=z.infolist()
                if len(members)>2000: raise PluginError("Too many ZIP entries")
                roots=set(); total=0
                for item in members:
                    rel=PurePosixPath(item.filename.replace("\\","/"))
                    if rel.is_absolute() or ".." in rel.parts or not rel.parts or ":" in rel.parts[0]:
                        raise PluginError("Unsafe ZIP path")
                    total+=item.file_size
                    if total>100*1024*1024: raise PluginError("ZIP expands beyond 100 MB")
                    if (item.external_attr>>16)&0o170000==0o120000: raise PluginError("ZIP symlink rejected")
                    roots.add(rel.parts[0])
                if len(roots)!=1: raise PluginError("ZIP must contain one top-level plugin folder")
                for item in members:
                    if item.is_dir():
                        continue
                    rel = PurePosixPath(item.filename.replace("\\", "/"))
                    destination = (stage.joinpath(*rel.parts)).resolve()
                    if not destination.is_relative_to(stage.resolve()):
                        raise PluginError("ZIP entry escapes staging directory")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(item, "r") as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target)
            folder=stage/next(iter(roots)); manifest=self._read(self._manifest_path(folder))
            dest=self.roots[0]/manifest["id"]
            if dest.exists(): raise PluginError("Plugin id already installed")
            folder.replace(dest)
            self.scan()
            return dict(self.states[manifest["id"]])
        finally: shutil.rmtree(stage,ignore_errors=True)

    def remove(self,pid):
        item=self.states.get(pid)
        if not item: raise PluginError("Plugin not found")
        self.disable(pid); folder=Path(item["path"]).resolve()
        if not any(folder.is_relative_to(root) for root in self.roots): raise PluginError("Unsafe plugin path")
        shutil.rmtree(folder); self.states.pop(pid,None)
