"""Exercise the NOVA PluginManager installation and lifecycle with the complete ZIP."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.event_bus import EventBus
from core.permission_manager import PermissionManager
from core.plugin_manager import PluginManager
from core.tool_registry import ToolRegistry


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.zip = args.zip.resolve()
    if not args.zip.is_file():
        raise FileNotFoundError(args.zip)

    previous = os.environ.get("LOCALAPPDATA")
    with tempfile.TemporaryDirectory(prefix="nova-presentation-plugin-qa-") as directory:
        root = Path(directory)
        os.environ["LOCALAPPDATA"] = str(root / "localappdata")
        policy = PermissionManager({
            "capabilities": {
                "filesystem.read": {"allowed": True, "require_confirmation": True},
                "filesystem.write": {"allowed": True, "require_confirmation": True},
            }
        }, confirmation_handler=lambda *_: True)
        registry = ToolRegistry(policy)
        manager = PluginManager(
            root=ROOT,
            plugin_settings={"plugin_dirs": []},
            tool_registry=registry,
            event_bus=EventBus(),
        )

        installed = manager.install_zip(args.zip)
        discovered = {item["id"]: item for item in manager.scan()}
        assert installed["id"] == "nova.presentation.studio"
        assert discovered["nova.presentation.studio"]["status"] == "disabled"
        manager.enable("nova.presentation.studio")

        tool_ids = {item["id"] for item in registry.describe_tools()}
        required = {
            "presentation.studio.pptx_create",
            "presentation.studio.pptx_add_slide_with_layout",
            "presentation.studio.pptx_add_component",
            "presentation.studio.pptx_save",
            "presentation.studio.pptx_inspect_slide",
            "presentation.studio.nova_pptx_set_widescreen",
            "presentation.studio.nova_pptx_apply_persian_rtl",
            "presentation.studio.engine_status",
        }
        missing = sorted(required - tool_ids)
        if missing:
            raise AssertionError(f"Required presentation tools were not registered: {missing}")

        status = registry.execute("presentation.studio.engine_status", {})
        assert status["process_running"] is True
        assert status["tool_count"] >= 20

        created = registry.execute("presentation.studio.pptx_create", {
            "name": "plugin-loader-smoke",
            "theme": "dark-violet",
        })
        if isinstance(created, dict) and created.get("error"):
            raise RuntimeError(created["error"])

        bridge = manager.instances["nova.presentation.studio"].bridge
        manager.disable("nova.presentation.studio")
        assert bridge.status()["process_running"] is False
        manager.remove("nova.presentation.studio")
        assert not (Path(os.environ["LOCALAPPDATA"]) / "NOVA_AI" / "plugins" / "nova.presentation.studio").exists()

        report = {
            "zip": str(args.zip),
            "plugin_id": installed["id"],
            "discovered_in_plugin_manager": True,
            "initially_disabled": True,
            "activated": True,
            "registered_tools": len(tool_ids),
            "required_tools_present": sorted(required),
            "mcp_process_started": status["process_running"],
            "mcp_engine_tool_count": status["tool_count"],
            "pptx_create_tool_call": created,
            "disabled_and_process_stopped": not bridge.status()["process_running"],
            "removed": True,
            "passed": True,
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))

    if previous is None:
        os.environ.pop("LOCALAPPDATA", None)
    else:
        os.environ["LOCALAPPDATA"] = previous
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
