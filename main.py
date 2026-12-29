"""NOVA AI core runtime and command-line entry point."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

from core.config import load_config
from core.event_bus import EventBus
from core.exceptions import NovaError
from core.model_manager import ModelManager
from core.ollama_client import OllamaClient
from core.permission_manager import PermissionManager
from core.planner import Planner
from core.plugin_manager import PluginManager
from core.router import Router
from core.task_manager import TaskManager
from core.tool_registry import ToolRegistry
from core.executor import Executor


def configure_logging(root: Path, level: str, data_dir: Path | None = None) -> None:
    # Bundled resources may be extracted to a read-only temporary directory.
    # Logs and mutable state therefore belong in the per-user writable data dir.
    log_root = Path(data_dir) if data_dir else root
    log_dir = log_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[logging.FileHandler(log_dir / "nova.log", encoding="utf-8"), logging.StreamHandler()],
    )


def build_runtime(
    root: Path,
    confirmation_handler=None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    config = load_config(root)
    configure_logging(root, str(config.settings.get("log_level", "INFO")), data_dir=data_dir)
    logger = logging.getLogger("nova")
    event_bus = EventBus()
    client = OllamaClient(config.ollama_base_url, timeout_seconds=config.timeout_seconds)
    model_manager = ModelManager(
        client, config.model_roles, config.keep_alive, config.unload_on_shutdown,
        options=config.settings.get("ollama_options", {}), logger=logger,
    )
    permissions = PermissionManager(config.permission_policy, confirmation_handler=confirmation_handler)
    registry = ToolRegistry(permissions, logger=logger)
    plugin_manager = PluginManager(
        root=root,
        plugin_settings=config.plugin_settings,
        tool_registry=registry,
        event_bus=event_bus,
        logger=logger,
    )
    loaded_plugins = plugin_manager.load_enabled_plugins()
    planner = Planner(model_manager)
    executor = Executor(model_manager)
    task_manager = TaskManager(max_workers=int(config.settings.get("task_workers", 1)))
    router = Router(planner, executor, registry, task_manager=task_manager, event_bus=event_bus)
    return {
        "config": config,
        "client": client,
        "models": model_manager,
        "permissions": permissions,
        "registry": registry,
        "plugins": loaded_plugins,
        "plugin_manager": plugin_manager,
        "tasks": task_manager,
        "router": router,
        "logger": logger,
    }


def print_doctor(runtime: dict[str, Any]) -> int:
    config = runtime["config"]
    client = runtime["client"]
    print(f"NOVA AI environment check\nOllama: {config.ollama_base_url}")
    try:
        names = client.list_models()
    except NovaError as exc:
        print(f"[FAIL] Ollama is unavailable: {exc}")
        print("Start Ollama, then run: ollama list")
        return 1
    print("[OK] Ollama API is reachable")
    for role, model_name in config.model_roles.items():
        matched = model_name in names
        print(f"[{ 'OK' if matched else 'MISSING' }] {role}: {model_name}")
    print(f"[OK] Plugins loaded: {len(runtime['plugins'])}")
    print(f"[OK] Tools registered: {len(runtime['registry'].list_tools())}")
    if config.unload_on_shutdown:
        print("[OK] Active model will be unloaded on shutdown")
    return 0


def chat_loop(runtime: dict[str, Any]) -> int:
    router = runtime["router"]
    models = runtime["models"]
    logger = runtime["logger"]
    print("NOVA AI — local CLI (type /exit to quit, /tools to list tools)")
    try:
        while True:
            try:
                request = input("\nYou> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not request:
                continue
            if request.lower() in {"/exit", "/quit"}:
                break
            if request.lower() == "/tools":
                for item in runtime["registry"].list_tools():
                    print(f"- {item['id']}: {item['description']}")
                continue
            try:
                print("\nNOVA> " + router.handle(request))
            except NovaError as exc:
                logger.exception("Request failed")
                print(f"\n[خطا] {exc}")
    finally:
        runtime["tasks"].shutdown()
        runtime["plugin_manager"].shutdown()
        models.shutdown()
    return 0


def confirm_sensitive_operation(tool_id: str, permission: str, reason: str) -> bool:
    print("\nدرخواست مجوز عملیات حساس")
    print(f"ابزار: {tool_id}\nمجوز: {permission}\nدلیل: {reason}")
    answer = input("اجازه برای همین اجرا داده شود؟ [y/N]: ").strip().lower()
    return answer in {"y", "yes"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NOVA AI modular local assistant")
    parser.add_argument("command", choices=("chat", "doctor", "plugins"), nargs="?", default="chat")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    try:
        runtime = build_runtime(args.root, confirmation_handler=confirm_sensitive_operation)
        if args.command == "doctor":
            try:
                return print_doctor(runtime)
            finally:
                runtime["tasks"].shutdown()
                runtime["plugin_manager"].shutdown()
                runtime["models"].shutdown()
        if args.command == "plugins":
            print("Loaded plugins:")
            for plugin_id in runtime["plugins"]:
                print(f"- {plugin_id}")
            print("Registered tools:")
            for item in runtime["registry"].list_tools():
                print(f"- {item['id']}: {item['description']}")
            runtime["tasks"].shutdown()
            runtime["plugin_manager"].shutdown()
            runtime["models"].shutdown()
            return 0
        return chat_loop(runtime)
    except (NovaError, OSError, ValueError) as exc:
        print(f"NOVA startup error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
