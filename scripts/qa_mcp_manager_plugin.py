from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

from core.event_bus import EventBus
from core.permission_manager import PermissionManager
from core.plugin_manager import PluginManager
from core.tool_registry import ToolRegistry


def make_stub(path: Path) -> None:
    path.write_text(
        """import json, sys
for line in sys.stdin:
    request = json.loads(line)
    method = request.get('method')
    request_id = request.get('id')
    if method == 'notifications/initialized':
        continue
    if method == 'server/discover':
        response = {'jsonrpc':'2.0','id':request_id,'error':{'code':-32601,'message':'legacy'}}
    elif method == 'initialize':
        p = request.get('params', {})
        response = {'jsonrpc':'2.0','id':request_id,'result':{
            'protocolVersion':p.get('protocolVersion','2025-11-25'),
            'serverInfo':{'name':'NOVA QA Echo','version':'1.0'},
            'capabilities':{'tools':{'listChanged':True}}}}
    elif method == 'tools/list':
        response = {'jsonrpc':'2.0','id':request_id,'result':{'tools':[{
            'name':'sum','description':'Add two integer numbers.',
            'inputSchema':{'type':'object','required':['a','b'],'properties':{
                'a':{'type':'integer'},'b':{'type':'integer'}},'additionalProperties':False}}]}}
    elif method == 'tools/call':
        a = request.get('params',{}).get('arguments',{})
        response = {'jsonrpc':'2.0','id':request_id,'result':{
            'isError':False,'content':[{'type':'text','text':str(int(a['a'])+int(a['b']))}]}}
    elif method == 'ping':
        response = {'jsonrpc':'2.0','id':request_id,'result':{}}
    else:
        response = {'jsonrpc':'2.0','id':request_id,'error':{'code':-32601,'message':'unknown'}}
    if request_id is not None:
        sys.stdout.write(json.dumps(response)+'\\n')
        sys.stdout.flush()
""",
        encoding="utf-8",
    )


def text_result(result) -> str:
    if isinstance(result, dict):
        if result.get("isError") or result.get("is_error"):
            raise RuntimeError("MCP tool returned isError=true: " + str(result))
        parts = result.get("content") or []
        texts = [str(x.get("text", "")) for x in parts if isinstance(x, dict)]
        if texts:
            return "\n".join(texts)
        structured = result.get("structuredContent") or result.get("structured_content")
        if structured is not None:
            return json.dumps(structured, ensure_ascii=False)
    return str(result)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--engine-source", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.zip = args.zip.resolve()
    args.engine_source = args.engine_source.resolve()
    args.output_dir = args.output_dir.resolve()
    args.report = args.report.resolve()
    if not args.zip.is_file():
        raise FileNotFoundError(args.zip)
    if not (args.engine_source / "pyproject.toml").is_file():
        raise FileNotFoundError("Pinned upstream chuk-mcp-pptx checkout is missing pyproject.toml.")

    original_local = os.environ.get("LOCALAPPDATA")
    original_data_dir = os.environ.get("NOVA_DATA_DIR")
    plugin_manager = None
    report: dict = {"checks": {}, "deck": {}, "engine": {}, "passed": False}
    args.output_dir.mkdir(parents=True, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory(prefix="nova-mcp-manager-e2e-") as temp:
            temp_root = Path(temp)
            local = temp_root / "localappdata"
            os.environ["LOCALAPPDATA"] = str(local)
            os.environ["NOVA_DATA_DIR"] = str(temp_root / "nova-data")

            allow = {
                name: {"allowed": True, "require_confirmation": False}
                for name in (
                    "process.execute", "network.access", "filesystem.read",
                    "filesystem.write", "user_data.access", "nova.tools",
                )
            }
            permissions = PermissionManager(
                {"capabilities": allow},
                confirmation_handler=lambda *_: True,
                logger=logging.getLogger("nova.mcp.qa"),
            )
            registry = ToolRegistry(permissions)
            plugin_manager = PluginManager(
                root=ROOT,
                plugin_settings={"plugin_dirs": [], "enabled": {}},
                tool_registry=registry,
                event_bus=EventBus(),
                logger=logging.getLogger("nova.mcp.qa"),
            )

            installed = plugin_manager.install_zip(args.zip)
            assert installed["id"] == "nova.mcp.manager"
            plugin_manager.scan()
            plugin_manager.enable("nova.mcp.manager")
            plugin = plugin_manager.instances["nova.mcp.manager"]
            manager = plugin.manager
            assert manager.base_python and manager.base_python.is_file()
            report["checks"]["install_through_real_plugin_manager"] = True
            report["checks"]["plugin_activated"] = True
            report["checks"]["private_python_runtime_available"] = str(manager.base_python)

            stub = temp_root / "stub_mcp.py"
            make_stub(stub)
            manager.add_server({
                "id": "echo-smoke",
                "name": "STDIO Echo Smoke",
                "transport": "stdio",
                "runtime": "system",
                "command": sys.executable,
                "args": ["-u", str(stub)],
                "cwd": str(temp_root),
                "permissions": [],
                "timeout_seconds": 10,
            })
            echo_server = manager.connect_server("echo-smoke", confirmed=True)
            assert echo_server["status"] == "connected"
            assert echo_server["tool_count"] == 1
            echo_id = echo_server["tools"][0]["tool_id"]
            echo_result = registry.execute(echo_id, {"a": 19, "b": 23})
            assert "42" in text_result(echo_result)
            assert manager.test_server("echo-smoke")["ok"]
            report["checks"]["stdio_handshake_tools_list_and_real_call"] = True
            manager.disconnect_server("echo-smoke")
            assert echo_id not in {x["id"] for x in registry.list_tools()}
            echo_server = manager.connect_server("echo-smoke", confirmed=True)
            assert echo_server["status"] == "connected"
            manager.delete_server("echo-smoke")
            report["checks"]["disconnect_reconnect_and_dynamic_unregister"] = True

            source_target = manager.sources_dir / "chuk-mcp-pptx"
            if source_target.exists():
                shutil.rmtree(source_target)
            shutil.copytree(
                args.engine_source,
                source_target,
                ignore=shutil.ignore_patterns(".git", ".pytest_cache", "__pycache__", "tests", "outputs"),
            )
            output_dir = args.output_dir
            output_dir.mkdir(parents=True, exist_ok=True)
            engine_cfg = {
                "id": "chuk-pptx",
                "name": "IBM Chuk MCP PowerPoint",
                "description": "Upstream chuk-mcp-pptx via stdio and private Python runtime.",
                "transport": "stdio",
                "runtime": "python",
                "command": "python",
                "args": ["-c", "from chuk_mcp_pptx.server import mcp; mcp.run_stdio()"],
                "cwd": str(source_target),
                "source_dir": str(source_target),
                "env": {
                    "CHUK_ARTIFACTS_PROVIDER": "filesystem",
                    "CHUK_ARTIFACTS_PATH": str(output_dir / "artifacts"),
                    "MCP_LOG_LEVEL": "WARNING",
                    "PYTHONUTF8": "1",
                    "MCP_STDIO": "1",
                    "MCP_TRANSPORT": "stdio",
                },
                "permissions": ["filesystem.read", "filesystem.write"],
                "timeout_seconds": 120,
                "autostart": False,
            }
            manager.add_server(engine_cfg)
            print("QA: installing Chuk dependencies in the private per-server Python runtime", flush=True)
            dependency_report = manager.install_python_dependencies("chuk-pptx", confirmed=True)
            print("QA: private Chuk dependencies installed", flush=True)
            report["engine"]["private_runtime"] = dependency_report["runtime_path"]
            report["checks"]["chuk_dependencies_installed_in_per_server_runtime"] = True

            print("QA: connecting to Chuk PowerPoint via upstream StdioSyncTransport (mcp.run_stdio)", flush=True)
            try:
                engine_server = manager.connect_server("chuk-pptx", confirmed=True)
            except Exception:
                report["engine"]["connection_logs"] = manager.get_logs("chuk-pptx")[-100:]
                report["engine"]["connection_status"] = manager.summary("chuk-pptx")
                raise
            print("QA: Chuk MCP connected", flush=True)
            engine_tools = {item["name"]: item["tool_id"] for item in engine_server["tools"]}
            report["engine"]["server_info"] = engine_server["server_info"]
            report["engine"]["tool_count"] = engine_server["tool_count"]
            required_names = {
                "pptx_create", "pptx_list_layouts", "pptx_add_slide_with_layout",
                "pptx_save", "pptx_inspect_slide", "pptx_fix_slide_layout", "pptx_analyze_presentation_layout",
            }
            missing = sorted(required_names - set(engine_tools))
            if missing:
                raise AssertionError("Upstream Chuk MCP tools were not discovered: " + ", ".join(missing))
            report["checks"]["upstream_chuk_mcp_tools_discovered"] = True

            def call(name: str, values: dict) -> str:
                tool_id = engine_tools[name]
                return text_result(registry.execute(tool_id, values))

            deck_name = "NOVA Solar System FA"
            print("QA: calling pptx_create", flush=True)
            create_message = call("pptx_create", {"name": deck_name, "theme": "dark-violet"})
            if "error" in create_message.lower() and "presentation" in create_message.lower():
                raise RuntimeError("pptx_create failed: " + create_message)

            layout_text = call("pptx_list_layouts", {})
            match = re.search(r"(?m)^\s*(\d+):\s+Title and Content", layout_text)
            content_layout = int(match.group(1)) if match else 1

            slides = [
                ("منظومهٔ شمسی", ["سفری از خورشید تا دورترین سیاره‌ها", "شناخت سیاره‌ها، قمرها و اجرام کوچک"]),
                ("خورشید؛ ستارهٔ منظومه", ["منبع اصلی نور و گرما", "بیش از ۹۹ درصد جرم منظومهٔ شمسی در خورشید متمرکز است", "انرژی آن از همجوشی هسته‌ای تأمین می‌شود"]),
                ("عطارد و زهره", ["عطارد نزدیک‌ترین سیاره به خورشید است", "زهره جوّ بسیار چگال و دمای سطحی بالایی دارد", "هر دو سیاره سطح سنگی دارند"]),
                ("زمین؛ خانهٔ ما", ["وجود آب مایع پایدار در سطح", "جوّ و میدان مغناطیسی به حفاظت از حیات کمک می‌کنند", "یک قمر طبیعی: ماه"]),
                ("مریخ؛ سیارهٔ سرخ", ["سطح غنی از اکسیدهای آهن", "آتشفشان‌ها و دره‌های عظیم", "نشانه‌هایی از آب مایع در گذشتهٔ دور"]),
                ("کمربند سیارکی", ["میان مدار مریخ و مشتری قرار دارد", "سرس بزرگ‌ترین جرم کمربند است", "سیارک‌ها بقایای شکل‌گیری منظومه‌اند"]),
                ("مشتری و زحل", ["مشتری بزرگ‌ترین سیاره و دارای طوفان بزرگ سرخ است", "زحل به حلقه‌های درخشان و گسترده شهرت دارد", "هر دو غول گازی هستند"]),
                ("اورانوس و نپتون", ["اورانوس با محور چرخش بسیار مایل", "نپتون بادهای بسیار سریع دارد", "هر دو غول یخی و بسیار دور از خورشیدند"]),
                ("دنباله‌دارها و اجرام دوردست", ["دنباله‌دارها از یخ، غبار و سنگ ساخته شده‌اند", "کمربند کویپر فراتر از نپتون قرار دارد", "ابر اورت یک ناحیهٔ دوردست فرضی است"]),
                ("کاوش آینده", ["ماموریت‌های رباتیک داده‌های علمی تازه فراهم می‌کنند", "تلسکوپ‌ها جوّ سیاره‌های دور را بررسی می‌کنند", "پرسش‌های تازه، مسیر اکتشاف بعدی را می‌سازند"]),
            ]
            for index, (title, bullets) in enumerate(slides):
                print("QA: adding Persian slide " + str(index + 1) + "/10", flush=True)
                layout = 0 if index == 0 else content_layout
                args_slide = {"layout_index": layout, "title": title, "presentation": deck_name}
                if index == 0:
                    args_slide["subtitle"] = "آشنایی با خورشید، سیاره‌ها و اجرام آسمانی"
                else:
                    args_slide["content"] = bullets
                response = call("pptx_add_slide_with_layout", args_slide)
                if "error" in response.lower() and "slide" in response.lower():
                    raise RuntimeError("Could not add slide " + str(index + 1) + ": " + response)
            layout_fixes = []
            for index in range(len(slides)):
                print("QA: fixing layout slide " + str(index + 1) + "/10", flush=True)
                fix_message = call("pptx_fix_slide_layout", {
                    "slide_index": index,
                    "fix_overlaps": True,
                    "fix_bounds": True,
                    "fix_spacing": True,
                    "maintain_relative_positions": True,
                    "presentation": deck_name,
                })
                layout_fixes.append({"slide_index": index, "result": fix_message})
            report["deck"]["layout_fixes"] = layout_fixes
            deck_path = output_dir / "solar_system_fa.pptx"
            print("QA: saving layout-corrected PowerPoint", flush=True)
            save_message = call("pptx_save", {"path": str(deck_path), "presentation": deck_name})
            if not deck_path.is_file() or deck_path.stat().st_size < 5000:
                raise RuntimeError("Upstream pptx_save did not create an actual PPTX file: " + save_message)
            report["checks"]["pptx_saved_by_upstream_engine"] = True

            slide_inspections = []
            for index in range(len(slides)):
                print("QA: inspecting layout slide " + str(index + 1) + "/10", flush=True)
                slide_inspections.append(call("pptx_inspect_slide", {
                    "slide_index": index, "include_measurements": True, "check_overlaps": True,
                    "presentation": deck_name,
                }))
            analysis = call("pptx_analyze_presentation_layout", {"presentation": deck_name})
            # Close the child first; Windows can keep native .pyd files locked while
            # the MCP worker is still running, even though python-pptx uses a new process.
            manager.disconnect_server("chuk-pptx")
            report["checks"]["chuk_server_stopped_before_offline_verification"] = True
            private_python = Path(dependency_report["runtime_path"])
            verify_code = (
                "import json,sys,zipfile; from pptx import Presentation; "
                "p=Presentation(sys.argv[1]); "
                "z=zipfile.ZipFile(sys.argv[1]); "
                "assert z.testzip() is None; "
                "print(json.dumps({'slides':len(p.slides),'width_emu':p.slide_width,"
                "'height_emu':p.slide_height,'titles':[s.shapes.title.text if s.shapes.title else '' for s in p.slides],"
                "'text_chars':sum(len(sh.text) for s in p.slides for sh in s.shapes if getattr(sh,'has_text_frame',False))}))"
            )
            checked = subprocess.run(
                [str(private_python), "-c", verify_code, str(deck_path)],
                cwd=str(source_target), capture_output=True, text=True, timeout=90, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if checked.returncode:
                raise RuntimeError("python-pptx could not reopen the generated file: " + checked.stderr[-2000:])
            deck_check = json.loads(checked.stdout.strip().splitlines()[-1])
            ratio = deck_check["width_emu"] / deck_check["height_emu"]
            is_16_9 = abs(ratio - (16 / 9)) <= 0.02
            is_4_3 = abs(ratio - (4 / 3)) <= 0.02
            if deck_check["slides"] != 10 or not (is_16_9 or is_4_3):
                raise AssertionError("PPTX verification failed: " + json.dumps(deck_check, ensure_ascii=True))
            report["deck"] = {
                "path": str(deck_path),
                "size_bytes": deck_path.stat().st_size,
                "slide_count": deck_check["slides"],
                "aspect_ratio": ratio,
                "aspect_ratio_label": "16:9" if is_16_9 else "4:3",
                "upstream_engine_exposes_widescreen_option": is_16_9,
                "titles": deck_check["titles"],
                "text_characters": deck_check["text_chars"],
                "zip_integrity": True,
                "python_pptx_reopened": True,
                "slide_inspections": [value[:6000] for value in slide_inspections],
                "layout_analysis": analysis[:20000],
                "note": (
                    "The pinned upstream chuk-mcp-pptx 0.4.1 creates the default 4:3 python-pptx canvas; "
                    "its advertised MCP tool set does not include a slide-size/widescreen setter."
                    if is_4_3 else "The upstream engine produced a widescreen deck."
                ),
            }
            report["checks"]["pptx_opens_and_is_editable"] = True
            report["checks"]["ten_slides_persian_text"] = True
            report["checks"]["valid_slide_geometry"] = True
            report["checks"]["sixteen_by_nine_geometry"] = is_16_9
            report["checks"]["upstream_default_four_by_three"] = is_4_3
            report["checks"]["layout_overlap_analysis_completed"] = True
            issue_match = re.search(r"Total slides with issues:\s*(\d+)", analysis)
            slide_inspections_clean = all("No layout issues detected" in value for value in slide_inspections)
            reported_issue_slides = int(issue_match.group(1)) if issue_match else (
                0 if "No layout issues detected in presentation" in analysis else None
            )
            report["deck"]["layout_issue_slides"] = reported_issue_slides
            report["checks"]["slide_inspections_report_zero_issues"] = slide_inspections_clean
            report["checks"]["layout_analysis_reports_zero_issues"] = (
                reported_issue_slides == 0 and slide_inspections_clean
            )
            report["checks"]["layout_analysis_report_available"] = bool(analysis)

            manager.disconnect_server("chuk-pptx")
            manager.delete_server("chuk-pptx")
            plugin_manager.disable("nova.mcp.manager")
            assert "nova.mcp.manager" not in plugin_manager.instances
            assert not any(item["plugin_id"] == "nova.mcp.manager" for item in registry.describe_tools())
            plugin_manager.remove("nova.mcp.manager")
            report["checks"]["disconnect_delete_plugin_disable_remove"] = True
            report["checks"]["registry_clean_after_removal"] = True
            report["checks"]["chuk_engine_tools_were_registered_and_called"] = True
            report["checks"]["all_required_mcp_smoke_checks"] = True
            report["passed"] = True

    except Exception as exc:
        report["error"] = str(exc)
        report["traceback"] = traceback.format_exc()
        active_manager = locals().get("manager")
        if active_manager is not None:
            for server_id in ("echo-smoke", "chuk-pptx"):
                try:
                    report.setdefault("server_logs", {})[server_id] = active_manager.get_logs(server_id)[-100:]
                    report.setdefault("server_status", {})[server_id] = active_manager.summary(server_id)
                except Exception:
                    pass
        report["passed"] = False
    finally:
        if plugin_manager is not None:
            try:
                plugin_manager.shutdown()
            except Exception:
                report["shutdown_error"] = traceback.format_exc()
        if original_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = original_local
        if original_data_dir is None:
            os.environ.pop("NOVA_DATA_DIR", None)
        else:
            os.environ["NOVA_DATA_DIR"] = original_data_dir

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # Windows Actions runners may use cp1252 for stdout; keep the UTF-8 QA file intact and emit ASCII-safe console JSON.
    print(json.dumps(report, ensure_ascii=True, indent=2))
    if not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
