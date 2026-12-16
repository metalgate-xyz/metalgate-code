"""dcode extension factory for the contextual symbol search tools.

Wires the language-specific tracer into the dcode extension registrar and
exposes the six code-navigation tools to the model.

Runs entirely host-side: the language servers (``ty`` for Python,
``gopls`` for Go) are launched as local subprocesses against the project
root (``api.cwd``), and file access is direct on the host filesystem.
No sandbox backend is constructed or required.

The async ``extension()`` factory runs on the event loop, so blocking
work (``mkdir``, SQLite open) is offloaded to a thread via
``asyncio.to_thread`` to avoid tripping dcode's blocking-call detector.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from .cache import CodeCache
from .go_tracer import GoTracer
from .python_tracer import PythonTracer
from .tools import make_tools
from .tracer_base import Tracer

if TYPE_CHECKING:
    from deepagents_code.extensions import ExtensionAPI

_Language = Literal["go", "python"]
"""Languages with a tracer; detection returning None means "unsupported"."""


def _venv_bin() -> str | None:
    """Return the bin directory of the running interpreter's venv, or None.

    uv-created venvs are not auto-activated, so ``ty`` is not on ``PATH``
    even though it lives next to ``sys.executable``.  The Python tracer
    uses this to locate the venv's ``ty`` binary directly.
    """
    exe = Path(sys.executable)
    if exe.parent.name in ("bin", "Scripts"):
        return str(exe.parent)
    return None


def _detect_language(root: str) -> _Language | None:
    """Detect the dominant language of the project, or None if unknown.

    None means unsupported: callers register no tools rather than
    binding the wrong language's engine to the project.
    """
    root_path = Path(root)
    if (root_path / "go.mod").exists():
        return "go"
    for marker in ("pyproject.toml", "setup.py", "requirements.txt"):
        if (root_path / marker).exists():
            return "python"
    if next(root_path.glob("*.py"), None) is not None:
        return "python"
    return None


def _create_tracer(
    root: str,
    cache: CodeCache,
    language: _Language,
) -> Tracer:
    """Create the tracer for a known *language*; detection is the
    caller's job (`_detect_language`).
    """
    if language == "go":
        return GoTracer(root=root, cache=cache)
    return PythonTracer(root=root, cache=cache, venv_bin=_venv_bin())


def get_code_tools(
    cwd: str,
    cache_path: str | None = None,
    language: _Language | None = None,
) -> list:
    """Build and return the code-navigation tool functions.

    Detects the language when not given and returns an empty list for a
    project it cannot classify. Used by the extension factory and by
    tests.
    """
    if language is None:
        language = _detect_language(cwd)
        if language is None:
            return []

    if cache_path is None:
        cache_path = str(Path(cwd) / ".metalgate" / "context_cache.db")

    Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
    cache = CodeCache(cache_path)
    tracer = _create_tracer(root=cwd, cache=cache, language=language)
    return make_tools(tracer)


async def extension(api: ExtensionAPI) -> None:
    """Register the code-navigation tools for this session.

    Registers nothing when the project language is neither Go nor Python.
    """
    language = await asyncio.to_thread(_detect_language, str(api.cwd))
    if language is None:
        return

    cache_path = str(Path(api.cwd) / ".metalgate" / "context_cache.db")
    # mkdir + SQLite open are blocking; offload them off the event loop.
    await asyncio.to_thread(
        lambda: Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
    )
    cache = await asyncio.to_thread(CodeCache, cache_path)
    tracer = await asyncio.to_thread(_create_tracer, str(api.cwd), cache, language)

    for tool in make_tools(tracer):
        api.register_tool(tool)

    api.on_shutdown(tracer.stop)
