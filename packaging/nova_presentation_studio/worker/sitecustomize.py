"""Private embeddable-runtime import path for the vendored Chuk source tree."""
from __future__ import annotations
import sys
from pathlib import Path

_runtime = Path(__file__).resolve().parent
_plugin = _runtime.parent
_engine_src = _plugin / "engine" / "src"
if _engine_src.is_dir():
    sys.path.insert(0, str(_engine_src))
