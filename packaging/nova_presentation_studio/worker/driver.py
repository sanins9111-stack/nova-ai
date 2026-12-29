"""MCP stdio client worker used only inside NOVA's plugin-private Python runtime."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any


def _dump(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _dump(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dump(item) for item in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _dump(model_dump(mode="json", by_alias=True))
    text = getattr(value, "text", None)
    if isinstance(text, str):
        return {"text": text}
    return str(value)


def _tool_record(tool: Any) -> dict[str, Any]:
    return {
        "name": str(getattr(tool, "name", "")),
        "description": str(getattr(tool, "description", "") or ""),
        "input_schema": _dump(getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {"type": "object"}),
    }


def _result_record(result: Any) -> dict[str, Any]:
    content = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            content.append(text)
        else:
            content.append(_dump(item))
    structured = getattr(result, "structuredContent", None)
    if structured is None:
        structured = getattr(result, "structured_content", None)
    return {
        "is_error": bool(getattr(result, "isError", False) or getattr(result, "is_error", False)),
        "text": content,
        "structured_content": _dump(structured) if structured is not None else None,
    }


async def _serve(engine_host: Path, data_dir: Path, start_timeout: int) -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["MCP_STDIO"] = "1"
    env["CHUK_ARTIFACTS_PROVIDER"] = "filesystem"
    env["CHUK_ARTIFACTS_PATH"] = str(data_dir / "artifacts")
    env["NOVA_PRESENTATION_DATA_DIR"] = str(data_dir)

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(engine_host)],
        env=env,
        cwd=str(data_dir),
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await asyncio.wait_for(session.initialize(), timeout=max(15, start_timeout))
            listed = await session.list_tools()
            tools = [_tool_record(item) for item in listed.tools]
            sys.stdout.write(json.dumps({"ready": True, "tools": tools}, ensure_ascii=False) + "\n")
            sys.stdout.flush()

            while True:
                line = await asyncio.to_thread(sys.stdin.readline)
                if not line:
                    break
                request: dict[str, Any] = {}
                try:
                    request = json.loads(line)
                    request_id = request.get("id")
                    method = request.get("method")
                    if method == "shutdown":
                        response = {"id": request_id, "ok": True, "result": {"stopped": True}}
                        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                        sys.stdout.flush()
                        break
                    if method == "call_tool":
                        name = str(request.get("name", ""))
                        arguments = request.get("arguments") or {}
                        if not isinstance(arguments, dict):
                            raise ValueError("MCP tool arguments must be a JSON object")
                        result = await session.call_tool(name, arguments)
                        payload = {"id": request_id, "ok": True, "result": _result_record(result)}
                    elif method == "list_tools":
                        result = await session.list_tools()
                        payload = {"id": request_id, "ok": True, "result": {"tools": [_tool_record(item) for item in result.tools]}}
                    else:
                        raise ValueError(f"Unsupported worker method: {method}")
                except Exception as exc:
                    payload = {
                        "id": request.get("id") if isinstance(request, dict) else None,
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine-host", required=True, type=Path)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--start-timeout", type=int, default=90)
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    (args.data_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    try:
        return asyncio.run(_serve(args.engine_host.resolve(), args.data_dir.resolve(), args.start_timeout))
    except Exception as exc:
        sys.stdout.write(json.dumps({"ready": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
