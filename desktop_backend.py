"""NOVA desktop sidecar entry point; launched only by the Tauri host."""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path


def _configure_bootstrap_logging() -> logging.Logger:
    """Create a durable log before importing the application runtime.

    A PyInstaller windowed executable has no attached console, so relying on
    stdout/stderr can hide import and startup errors completely.
    """
    data_dir = Path(
        os.environ.get("NOVA_DATA_DIR", str(Path.home() / ".nova-ai"))
    ).expanduser().resolve()
    os.environ.setdefault("NOVA_DATA_DIR", str(data_dir))

    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "nova.log"

    handler = logging.FileHandler(log_file, encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[handler],
        force=True,
    )
    logger = logging.getLogger("nova.desktop")
    logger.info("NOVA desktop sidecar bootstrap started.")
    logger.info("Data directory: %s", data_dir)
    logger.info("Bootstrap log: %s", log_file)
    return logger


def main() -> int:
    parser = argparse.ArgumentParser(description="NOVA local desktop backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()

    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("The NOVA desktop backend may only bind to the local loopback interface.")
    if not os.environ.get("NOVA_API_TOKEN"):
        parser.error("NOVA_API_TOKEN must be provided by the Tauri desktop host.")

    logger = _configure_bootstrap_logging()
    logger.info("Starting authenticated local API on %s:%s.", args.host, args.port)

    # Import the ASGI object directly. Resolving "api:app" by string requires
    # a second importlib lookup, which is less reliable in a frozen one-file app.
    try:
        from api import app
    except Exception:
        logger.exception("NOVA API import/runtime initialization failed.")
        raise

    try:
        # The GUI sidecar has no console. Keep Uvicorn from installing stream
        # handlers that target the absent Windows stderr stream.
        import uvicorn

        uvicorn.run(
            app,
            host=args.host,
            port=args.port,
            log_config=None,
            log_level=None,
            access_log=False,
            reload=False,
        )
    except Exception:
        logger.exception("NOVA local API server failed.")
        raise

    logger.info("NOVA local API server stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
