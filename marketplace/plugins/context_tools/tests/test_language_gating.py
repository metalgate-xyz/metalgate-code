"""Tests for language detection and tool registration gating.

`_detect_language` returns "go", "python", or None. A None outcome means
no tools are registered.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from marketplace.plugins.context_tools.extension.cache import CodeCache
from marketplace.plugins.context_tools.extension.factory import (
    _create_tracer,
    _detect_language,
    extension,
    get_code_tools,
)
from marketplace.plugins.context_tools.extension.go_tracer import GoTracer
from marketplace.plugins.context_tools.extension.python_tracer import PythonTracer


class _RecordingApi:
    """Minimal ExtensionAPI double capturing registrations."""

    def __init__(self, cwd: str) -> None:
        self.cwd = cwd
        self.tools: list = []
        self.shutdown_hooks: list = []

    def register_tool(self, tool) -> None:
        self.tools.append(tool)

    def on_shutdown(self, hook) -> None:
        self.shutdown_hooks.append(hook)


def _cache(tmp_path: Path) -> CodeCache:
    db = tmp_path / "context_cache.db"
    return CodeCache(str(db))


class TestDetectLanguage:
    def test_go_root(self, tmp_path: Path) -> None:
        (tmp_path / "go.mod").write_text("module example.com/foo\n")
        assert _detect_language(str(tmp_path)) == "go"

    @pytest.mark.parametrize(
        "marker",
        ["pyproject.toml", "setup.py", "requirements.txt"],
    )
    def test_python_root_by_marker(self, tmp_path: Path, marker: str) -> None:
        (tmp_path / marker).write_text("")
        assert _detect_language(str(tmp_path)) == "python"

    def test_python_root_by_source_file(self, tmp_path: Path) -> None:
        (tmp_path / "main.py").write_text("print('hi')\n")
        assert _detect_language(str(tmp_path)) == "python"

    def test_go_wins_over_python(self, tmp_path: Path) -> None:
        # A mixed project is served by gopls; matches the original behavior.
        (tmp_path / "go.mod").write_text("module example.com/foo\n")
        (tmp_path / "main.py").write_text("print('hi')\n")
        assert _detect_language(str(tmp_path)) == "go"

    def test_unsupported_root_is_none(self, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'x'\n")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "main.rs").write_text("fn main() {}\n")
        assert _detect_language(str(tmp_path)) is None

    def test_empty_root_is_none(self, tmp_path: Path) -> None:
        assert _detect_language(str(tmp_path)) is None


class TestCreateTracer:
    def test_explicit_go(self, tmp_path: Path) -> None:
        tracer = _create_tracer(
            root=str(tmp_path), cache=_cache(tmp_path), language="go"
        )
        assert isinstance(tracer, GoTracer)

    def test_explicit_python(self, tmp_path: Path) -> None:
        tracer = _create_tracer(
            root=str(tmp_path), cache=_cache(tmp_path), language="python"
        )
        assert isinstance(tracer, PythonTracer)


class TestRegistrationGating:
    def test_unsupported_root_registers_no_tools(self, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'x'\n")
        api = _RecordingApi(str(tmp_path))

        # Duck-typed stand-in for ExtensionAPI.
        asyncio.run(extension(api))  # ty: ignore[invalid-argument-type]

        assert api.tools == []
        assert api.shutdown_hooks == []

    def test_unsupported_root_creates_no_cache_file(self, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'x'\n")
        api = _RecordingApi(str(tmp_path))

        asyncio.run(extension(api))  # ty: ignore[invalid-argument-type]

        assert not (tmp_path / ".metalgate" / "context_cache.db").exists()

    def test_get_code_tools_empty_for_unsupported_root(self, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'x'\n")
        assert get_code_tools(str(tmp_path)) == []

    def test_supported_root_still_registers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "main.py").write_text("print('hi')\n")
        # Point the cache away from the repo's .metalgate.
        monkeypatch.chdir(tmp_path)
        tools = get_code_tools(str(tmp_path))
        assert len(tools) == 7
        tool_names = {t.__name__ for t in tools}
        assert "goto_definition" in tool_names
        assert "find_symbol" in tool_names
