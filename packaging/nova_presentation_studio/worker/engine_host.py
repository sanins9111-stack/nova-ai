"""Launch the upstream Chuk server with small NOVA-specific presentation helpers.

The PowerPoint engine remains upstream code. These two additional MCP tools only
set slide dimensions and paragraph direction using python-pptx already supplied
by the upstream project.
"""
from __future__ import annotations

import asyncio
from typing import Any

from pptx.util import Inches

# Import server first so its local artifact store is initialized before the
# async server and its tool registry are loaded.
from chuk_mcp_pptx.server import main as upstream_main
from chuk_mcp_pptx.async_server import manager, mcp


@mcp.tool
async def nova_pptx_set_widescreen(
    width_inches: float = 13.333,
    height_inches: float = 7.5,
    presentation: str | None = None,
) -> str:
    """Set the current presentation to 16:9 (default 13.333 x 7.5 inches)."""
    if not (8.0 <= float(width_inches) <= 20.0 and 4.5 <= float(height_inches) <= 12.0):
        return "Error: slide dimensions are outside the supported range."
    result = await manager.get(presentation)
    if not result:
        return "Error: presentation not found."
    prs, metadata = result
    prs.slide_width = Inches(float(width_inches))
    prs.slide_height = Inches(float(height_inches))
    await manager.update(presentation)
    return f"Presentation size set to {width_inches:g} × {height_inches:g} inches (16:9 target)."


@mcp.tool
async def nova_pptx_apply_persian_rtl(
    presentation: str | None = None,
    font_name: str = "Tahoma",
) -> str:
    """Set paragraph direction to right-to-left and align text to the right."""
    result = await manager.get(presentation)
    if not result:
        return "Error: presentation not found."
    prs, metadata = result
    changed = 0
    for slide in prs.slides:
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            for paragraph in shape.text_frame.paragraphs:
                paragraph.alignment = 3  # PP_ALIGN.RIGHT
                p_pr = paragraph._p.get_or_add_pPr()
                p_pr.set("rtl", "1")
                for run in paragraph.runs:
                    run.font.name = font_name
                    run._r.get_or_add_rPr().set("lang", "fa-IR")
                    changed += 1
    await manager.update(presentation)
    return f"Applied right-to-left paragraph direction to {changed} text runs. Font requested: {font_name}."


def main() -> None:
    upstream_main()


if __name__ == "__main__":
    main()
