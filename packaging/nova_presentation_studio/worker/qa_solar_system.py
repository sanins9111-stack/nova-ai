"""Build and validate a 10-slide Persian solar-system presentation via Chuk MCP."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pptx import Presentation


SLIDES = [
    ("منظومهٔ شمسی", ["سفری از خورشید تا دورترین سیاره‌ها", "شناخت ساختار، سیاره‌ها و اکتشافات فضایی"]),
    ("منظومهٔ شمسی چیست؟", ["مجموعه‌ای از اجرام آسمانی که به‌واسطهٔ گرانش به خورشید وابسته‌اند.", "هشت سیاره، قمرها، سیارک‌ها، دنباله‌دارها و اجرام دوردست در آن حضور دارند.", "سن منظومهٔ شمسی حدود ۴٫۶ میلیارد سال است."]),
    ("خورشید؛ ستارهٔ مرکزی", ["خورشید بیش از ۹۹ درصد جرم منظومهٔ شمسی را در خود جای داده است.", "انرژی آن از همجوشی هسته‌ای هیدروژن به هلیوم تأمین می‌شود.", "نور خورشید در حدود ۸ دقیقه و ۲۰ ثانیه به زمین می‌رسد."]),
    ("سیاره‌های سنگی", ["عطارد: کوچک‌ترین سیاره و نزدیک‌ترین سیاره به خورشید.", "زهره: جوّ بسیار چگال و دمای سطحی بسیار بالا.", "زمین: تنها جهان شناخته‌شده با حیات.", "مریخ: سیاره‌ای سرد با نشانه‌های آب مایع در گذشتهٔ دور."]),
    ("زمین؛ خانهٔ ما", ["وجود آب مایع، جوّ محافظ و میدان مغناطیسی به پایداری محیط زیست کمک می‌کنند.", "ماه، تنها قمر طبیعی زمین، بر جزر و مد اثر می‌گذارد.", "فاصلهٔ متوسط زمین تا خورشید یک واحد نجومی است."]),
    ("غول‌های منظومه: مشتری و زحل", ["مشتری بزرگ‌ترین سیاره است و طوفان بزرگ سرخ آن قرن‌ها مشاهده شده است.", "زحل به حلقه‌های گسترده و چشمگیرش شناخته می‌شود.", "هر دو عمدتاً از هیدروژن و هلیوم تشکیل شده‌اند."]),
    ("اورانوس و نپتون", ["اورانوس با محور چرخش بسیار مایل خود، فصل‌های نامعمولی دارد.", "نپتون دورترین سیاره از خورشید است و بادهای بسیار سریعی دارد.", "این دو سیاره در گروه غول‌های یخی قرار می‌گیرند."]),
    ("فاصلهٔ سیاره‌ها از خورشید", ["فاصله‌ها به‌صورت میانگین و بر حسب واحد نجومی (AU) نمایش داده شده‌اند.", "مدار سیاره‌ها بیضوی است؛ فاصلهٔ واقعی در طول مدار تغییر می‌کند."]),
    ("قمرها و اجرام کوچک", ["کمربند سیارکی میان مریخ و مشتری قرار دارد.", "دنباله‌دارها از یخ، غبار و سنگ ساخته شده‌اند.", "پلوتو در گروه سیاره‌های کوتوله طبقه‌بندی می‌شود.", "ابر اورت، ناحیه‌ای بسیار دوردست و فرضی از اجرام یخی است."]),
    ("اکتشاف و جمع‌بندی", ["کاوشگرهای رباتیک، تلسکوپ‌ها و مأموریت‌های مداری شناخت ما را گسترش داده‌اند.", "هر سیاره محیطی منحصربه‌فرد دارد و منظومهٔ شمسی همچنان موضوع پژوهش است.", "پرسش پایانی: کدام جهان برای بررسی علمی بعدی جذاب‌تر است؟"]),
]


def _text(result: Any) -> str:
    if getattr(result, "isError", False):
        raise RuntimeError("MCP tool reported an error: " + " | ".join(
            getattr(item, "text", str(item)) for item in (getattr(result, "content", []) or [])
        ))
    parts = [getattr(item, "text", "") for item in (getattr(result, "content", []) or [])]
    value = "\n".join(part for part in parts if part)
    try:
        payload = json.loads(value)
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(str(payload["error"]))
    except json.JSONDecodeError:
        if value.strip().lower().startswith(("error:", "failed:")):
            raise RuntimeError(value)
    return value


async def run_qa(engine_host: Path, data_dir: Path, output: Path, report_path: Path) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "MCP_STDIO": "1",
        "CHUK_ARTIFACTS_PROVIDER": "filesystem",
        "CHUK_ARTIFACTS_PATH": str(data_dir / "artifacts"),
        "NOVA_PRESENTATION_DATA_DIR": str(data_dir),
    })
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(engine_host.resolve())],
        env=env,
        cwd=str(data_dir.resolve()),
    )

    print("QA: starting local Chuk MCP stdio server", flush=True)
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await asyncio.wait_for(session.initialize(), timeout=90)
            print("QA: MCP session initialized", flush=True)
            listed = await asyncio.wait_for(session.list_tools(), timeout=60)
            print(f"QA: discovered {len(listed.tools)} MCP tools", flush=True)
            tools = {item.name: item for item in listed.tools}
            required = {
                "pptx_create", "pptx_list_layouts", "pptx_add_slide_with_layout",
                "pptx_add_component", "pptx_save", "pptx_inspect_slide",
                "pptx_analyze_presentation_layout", "pptx_fix_slide_layout",
                "nova_pptx_set_widescreen", "nova_pptx_apply_persian_rtl",
            }
            missing = sorted(required - set(tools))
            if missing:
                raise RuntimeError(f"Chuk engine is missing required tools: {missing}")

            async def call(name: str, arguments: dict[str, Any] | None = None) -> str:
                print(f"QA: calling {name}", flush=True)
                result = await asyncio.wait_for(
                    session.call_tool(name, arguments or {}),
                    timeout=90,
                )
                return _text(result)

            presentation_name = "NOVA-Solar-System-FA"
            await call("pptx_create", {"name": presentation_name, "theme": "dark-violet"})
            print("QA: presentation created", flush=True)
            await call("nova_pptx_set_widescreen", {"width_inches": 13.333, "height_inches": 7.5})
            layouts_text = await call("pptx_list_layouts")
            layout_map: dict[str, int] = {}
            for line in layouts_text.splitlines():
                match = re.match(r"\s*(\d+)\s*:\s*(.*?)\s+-", line)
                if match:
                    layout_map[match.group(2).strip().lower()] = int(match.group(1))
            title_layout = next((idx for key, idx in layout_map.items() if "title slide" in key), 0)
            content_layout = next((idx for key, idx in layout_map.items() if "title and content" in key), 1)
            title_only_layout = next((idx for key, idx in layout_map.items() if "title only" in key), 5)

            for index, (title, bullets) in enumerate(SLIDES):
                if index == 0:
                    await call("pptx_add_slide_with_layout", {
                        "layout_index": title_layout,
                        "title": title,
                        "subtitle": "سفری علمی و تصویری در ۱۰ اسلاید",
                        "presentation": presentation_name,
                    })
                elif index == 6:
                    await call("pptx_add_slide_with_layout", {
                        "layout_index": title_only_layout, "title": title,
                        "presentation": presentation_name,
                    })
                    await call("pptx_add_component", {
                        "slide_index": index,
                        "component": "ColumnChart",
                        "left": 0.8, "top": 1.7, "width": 11.7, "height": 4.7,
                        "params": {
                            "title": "فاصلهٔ میانگین از خورشید (AU)",
                            "categories": ["عطارد", "زهره", "زمین", "مریخ", "مشتری", "زحل", "اورانوس", "نپتون"],
                            "series": {"فاصله": [0.39, 0.72, 1.0, 1.52, 5.2, 9.58, 19.2, 30.05]},
                        },
                        "presentation": presentation_name,
                    })
                elif index == 7:
                    await call("pptx_add_slide_with_layout", {
                        "layout_index": title_only_layout, "title": title,
                        "presentation": presentation_name,
                    })
                    await call("pptx_add_component", {
                        "slide_index": index,
                        "component": "Table",
                        "left": 0.7, "top": 1.7, "width": 12.0, "height": 4.8,
                        "params": {
                            "headers": ["سیاره", "گروه", "قمرهای شناخته‌شده"],
                            "data": [
                                ["عطارد", "سنگی", "۰"],
                                ["زهره", "سنگی", "۰"],
                                ["زمین", "سنگی", "۱"],
                                ["مریخ", "سنگی", "۲"],
                                ["مشتری", "غول گازی", "بسیار زیاد"],
                                ["زحل", "غول گازی", "بسیار زیاد"],
                                ["اورانوس", "غول یخی", "چند ده"],
                                ["نپتون", "غول یخی", "چند ده"],
                            ],
                            "variant": "striped",
                        },
                        "presentation": presentation_name,
                    })
                else:
                    await call("pptx_add_slide_with_layout", {
                        "layout_index": content_layout,
                        "title": title,
                        "content": bullets,
                        "presentation": presentation_name,
                    })

            await call("pptx_apply_theme", {"theme": "dark-violet", "presentation": presentation_name})
            rtl_result = await call("nova_pptx_apply_persian_rtl", {
                "presentation": presentation_name, "font_name": "Tahoma",
            })

            inspections = []
            fixed_slides = []
            for index in range(len(SLIDES)):
                result = await call("pptx_inspect_slide", {
                    "slide_index": index, "include_measurements": True,
                    "check_overlaps": True, "presentation": presentation_name,
                })
                if "LAYOUT ISSUES DETECTED" in result or "OUT OF BOUNDS" in result:
                    fix = await call("pptx_fix_slide_layout", {
                        "slide_index": index, "fix_overlaps": True, "fix_bounds": True,
                        "fix_spacing": True, "presentation": presentation_name,
                    })
                    fixed_slides.append({"slide": index, "fix": fix})
                    result = await call("pptx_inspect_slide", {
                        "slide_index": index, "include_measurements": True,
                        "check_overlaps": True, "presentation": presentation_name,
                    })
                inspections.append({
                    "slide": index,
                    "issues_reported": ("LAYOUT ISSUES DETECTED" in result or "OUT OF BOUNDS" in result),
                    "inspection": result,
                })

            layout_report = await call("pptx_analyze_presentation_layout", {"presentation": presentation_name})
            save_report = await call("pptx_save", {"path": str(output.resolve()), "presentation": presentation_name})
            if not output.is_file() or output.stat().st_size < 10_000:
                raise RuntimeError("Chuk MCP reported save but the local PPTX file is missing or unexpectedly small.")

    prs = Presentation(str(output))
    ratio = round(prs.slide_width / prs.slide_height, 5)
    text_runs = []
    geometry_issues = []
    for slide_index, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text_runs.append(shape.text_frame.text)
            if hasattr(shape, "left") and hasattr(shape, "width"):
                left, top = shape.left, shape.top
                right, bottom = left + shape.width, top + shape.height
                if left < 0 or top < 0 or right > prs.slide_width or bottom > prs.slide_height:
                    geometry_issues.append({"slide": slide_index, "shape": shape.name})
    chart_count = sum(1 for slide in prs.slides for shape in slide.shapes if getattr(shape, "has_chart", False))
    table_count = sum(1 for slide in prs.slides for shape in slide.shapes if getattr(shape, "has_table", False))
    with zipfile.ZipFile(output) as archive:
        required_parts = {"ppt/presentation.xml", "[Content_Types].xml"}
        if not required_parts.issubset(set(archive.namelist())):
            raise RuntimeError("The output is not a valid OOXML PowerPoint package.")

    report = {
        "engine": "IBM-Labs/chuk-mcp-pptx",
        "engine_commit": "b4cf39f924bfaa5e5086f8837913e8a97088292a",
        "presentation": presentation_name,
        "pptx_path": str(output),
        "file_size_bytes": output.stat().st_size,
        "slides": len(prs.slides),
        "slide_ratio": ratio,
        "is_16_9": abs(ratio - (16 / 9)) < 0.002,
        "text_shape_count": sum(1 for item in text_runs if item.strip()),
        "chart_count": chart_count,
        "table_count": table_count,
        "geometry_issues": geometry_issues,
        "inspection_results": inspections,
        "fixed_slides": fixed_slides,
        "rtl_result": rtl_result,
        "layout_report": layout_report,
        "save_result": save_report,
        "passed": (
            len(prs.slides) == 10
            and abs(ratio - (16 / 9)) < 0.002
            and not geometry_issues
            and all(not item["issues_reported"] for item in inspections)
        ),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["passed"]:
        raise RuntimeError("Presentation QA checks failed; inspect " + str(report_path))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine-host", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    report = asyncio.run(run_qa(args.engine_host, args.data_dir, args.output, args.report))
    print(json.dumps({key: value for key, value in report.items() if key not in {"inspection_results", "layout_report"}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
