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
        self.enabled=dict(plugin_settings.get("enabled",{})); self.modules={}; self.instances={}; self.states={}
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
        for p in self.roots: p.mkdir(parents=True,exist_ok=True)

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
        for base in self.roots:
            for folder in sorted(base.iterdir()) if base.is_dir() else []:
                if not folder.is_dir() or folder.name.startswith("."): continue
                path=self._manifest_path(folder)
                if not path: continue
                try:
                    m=self._read(path); pid=m["id"]
                    if pid in found: raise PluginError("Duplicate plugin id")
                    active=pid in self.modules
                    found[pid]={"id":pid,"name":m["name"],"description":m["description"],
                        "version":m["version"],"nova_version":m["nova_version"],"path":str(folder),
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
        spec=importlib.util.spec_from_file_location(module_name,entry,submodule_search_locations=[str(folder)])
        if not spec or not spec.loader: raise PluginError("Could not load plugin entrypoint")
        module=importlib.util.module_from_spec(spec); sys.modules[module_name]=module
        instance=None
        try:
            spec.loader.exec_module(module)
            factory=getattr(module,factory_name,None)
            if not callable(factory): raise PluginError("Plugin factory is not callable")
            cfg=folder/"config.yaml"; config=yaml.safe_load(cfg.read_text(encoding="utf-8")) if cfg.is_file() else {}
            ctx=PluginContext(plugin_id=pid,logger=self.log,plugin_dir=folder,config=config or {},
                register_tool=lambda d:self.registry.register(d,declared_permissions=set(m["permissions"])),
                unregister_tool=self.registry.unregister,
                authorize=self.registry.permission_manager.authorize,
                permission_policy=self.registry.permission_manager.policy)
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
            shutdown=getattr(instance,"shutdown",None)
            if callable(shutdown):
                try: shutdown()
                except Exception: self.log.exception("Plugin shutdown after activation failure failed: %s",pid)
            self.registry.unregister_plugin(pid); self._remove_module_tree(module_name)
            item.update(enabled=False,status="error",error=str(exc))
            self.enabled[pid]=False
            self._save_state()
            raise
        self.modules[pid]=module_name; self.instances[pid]=instance; self.enabled[pid]=True; self._save_state()
        item.update(enabled=True,status="active",error=None); self.events.publish("plugin.loaded",{"plugin_id":pid})
        return dict(item)

    @staticmethod
    def _remove_module_tree(module_name: str) -> None:
        for name in list(sys.modules):
            if name == module_name or name.startswith(module_name + "."):
                sys.modules.pop(name, None)

    def disable(self,pid):
        item=self.states.get(pid)
        if not item: raise PluginError("Plugin not found")
        instance=self.instances.pop(pid,None)
        shutdown=getattr(instance,"shutdown",None)
        if callable(shutdown):
            try: shutdown()
            except Exception: self.log.exception("Plugin shutdown failed: %s",pid)
        self.registry.unregister_plugin(pid)
        name=self.modules.pop(pid,None)
        if name: self._remove_module_tree(name)
        self.enabled[pid]=False; self._save_state(); item.update(enabled=False,status="disabled")
        return dict(item)

    def install_zip(self,archive:Path):
        if archive.stat().st_size>200*1024*1024: raise PluginError("ZIP exceeds 200 MB")
        stage=self.roots[0]/".staging"; shutil.rmtree(stage,ignore_errors=True); stage.mkdir()
        try:
            with zipfile.ZipFile(archive) as z:
                members=z.infolist()
                if len(members)>10000: raise PluginError("Too many ZIP entries")
                roots=set(); total=0
                for item in members:
                    rel=PurePosixPath(item.filename.replace("\\","/"))
                    if rel.is_absolute() or ".." in rel.parts or not rel.parts or ":" in rel.parts[0]:
                        raise PluginError("Unsafe ZIP path")
                    total+=item.file_size
                    if total>350*1024*1024: raise PluginError("ZIP expands beyond 350 MB")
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

    def shutdown(self):
        """Stop plugin-owned processes and unregister runtime state without changing saved enablement."""
        for pid, instance in list(self.instances.items()):
            stop = getattr(instance, "shutdown", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    self.log.exception("Plugin shutdown failed: %s", pid)
            self.registry.unregister_plugin(pid)
            module_name = self.modules.pop(pid, None)
            self.instances.pop(pid, None)
            if module_name:
                self._remove_module_tree(module_name)
            item = self.states.get(pid)
            if item:
                item.update(enabled=bool(self.enabled.get(pid, False)),
                            status="ready" if self.enabled.get(pid, False) else "disabled")

    def remove(self,pid):
        item=self.states.get(pid)
        if not item: raise PluginError("Plugin not found")
        self.disable(pid); folder=Path(item["path"]).resolve()
        if not any(folder.is_relative_to(root) for root in self.roots): raise PluginError("Unsafe plugin path")
        shutil.rmtree(folder); self.states.pop(pid,None)
