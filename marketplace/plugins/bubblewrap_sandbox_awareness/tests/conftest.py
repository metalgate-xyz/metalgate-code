"""pytest config: make the bubblewrap awareness extension importable.

The plugin is a marketplace catalog entry, not a Python package install.
These tests import the extension file directly by path, the same way dcode's
extension loader does, so the guidance logic is tested without a dcode server.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PLUGIN = Path(__file__).resolve().parent.parent
_MODULE = "bubblewrap_sandbox_awareness"

if _MODULE not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        _MODULE,
        _PLUGIN / "bubblewrap_awareness.py",
    )
    if _spec is None or _spec.loader is None:
        raise ImportError(f"could not load extension from {_PLUGIN}")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_MODULE] = _module
    _spec.loader.exec_module(_module)
