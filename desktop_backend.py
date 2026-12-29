"""NOVA desktop sidecar entry point; launched only by the Tauri host."""
from __future__ import annotations

import argparse
import logging
import os

import uvicorn


def main() -> int:
    parser = argparse.ArgumentParser(description="NOVA local desktop backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("The NOVA desktop backend may only bind to the local loopback interface.")
    if not os.environ.get("NOVA_API_TOKEN"):
        parser.error("NOVA_API_TOKEN must be provided by the Tauri desktop host.")
    logging.getLogger("uvicorn.access").disabled = True
    uvicorn.run(
        "api:app",
        host=args.host,
        port=args.port,
        log_level="warning",
        access_log=False,
        reload=False,
        workers=1,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
