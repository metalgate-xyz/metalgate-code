"""Tests for the per-call file-type guard in make_tools.

Tools bound to a Go tracer refuse non-`.go` files; tools bound to a
Python tracer refuse non-`.py`/`.pyi` files, returning an error dict.
"""

from __future__ import annotations

from pathlib import Path

from marketplace.plugins.context_tools.extension.cache import CodeCache
from marketplace.plugins.context_tools.extension.factory import get_code_tools


def _go_tools(tmp_path: Path) -> dict:
    (tmp_path / "go.mod").write_text("module example.com/foo\n")
    tools = get_code_tools(str(tmp_path))
    return {t.__name__: t for t in tools}


def _python_tools(tmp_path: Path) -> dict:
    (tmp_path / "main.py").write_text("print('hi')\n")
    tools = get_code_tools(str(tmp_path))
    return {t.__name__: t for t in tools}


_DICT_TOOLS = ("goto_definition", "get_source")
"""Tools whose success shape is a single dict."""

_LIST_TOOLS = ("get_file_outline", "get_callers", "get_callees")
"""Tools whose success shape is a list."""


def _result_containing_error(result) -> str:
    """Extract the guard's error message from a tool result."""
    if isinstance(result, dict):
        assert set(result) == {"error"}, result
        return result["error"]
    assert isinstance(result, list) and len(result) == 1, result
    assert set(result[0]) == {"error"}, result[0]
    return result[0]["error"]


def _call_file_tool(tool, name: str, file: str):
    """Invoke a file-taking tool with the arguments its schema requires."""
    if name == "get_file_outline":
        return tool(file)
    return tool(file, 1)


class TestGoToolRejectsWrongFileType:
    def test_all_file_tools_refuse_rust_file(self, tmp_path: Path) -> None:
        tools = _go_tools(tmp_path)
        (tmp_path / "main.rs").write_text("fn main() {}\n")
        rust = str(tmp_path / "main.rs")
        for name in _DICT_TOOLS + _LIST_TOOLS:
            result = _call_file_tool(tools[name], name, rust)
            msg = _result_containing_error(result)
            assert ".rs" in msg
            assert ".go" in msg

    def test_non_rs_wrong_types_also_refused(self, tmp_path: Path) -> None:
        tools = _go_tools(tmp_path)
        (tmp_path / "script.py").write_text("print('hi')\n")
        result = tools["get_file_outline"](str(tmp_path / "script.py"))
        msg = _result_containing_error(result)
        assert ".py" in msg
        assert ".go" in msg

    def test_go_file_passes_the_guard(self, tmp_path: Path) -> None:
        tools = _go_tools(tmp_path)
        go = tmp_path / "processor.go"
        go.write_text("package sample\n")
        # Outline runs end-to-end on a valid (empty) Go file.
        assert tools["get_file_outline"](str(go)) == []


class TestPythonToolRejectsWrongFileType:
    def test_all_file_tools_refuse_rust_file(self, tmp_path: Path) -> None:
        tools = _python_tools(tmp_path)
        (tmp_path / "main.rs").write_text("fn main() {}\n")
        rust = str(tmp_path / "main.rs")
        for name in _DICT_TOOLS + _LIST_TOOLS:
            result = _call_file_tool(tools[name], name, rust)
            msg = _result_containing_error(result)
            assert ".rs" in msg
            assert ".py" in msg

    def test_toml_file_refused(self, tmp_path: Path) -> None:
        tools = _python_tools(tmp_path)
        (tmp_path / "Cargo.toml").write_text("[package]\n")
        result = tools["get_source"](str(tmp_path / "Cargo.toml"), 1)
        msg = _result_containing_error(result)
        assert "Cargo.toml" in msg
        assert ".py" in msg

    def test_pyi_stub_is_accepted_by_the_guard(self, tmp_path: Path) -> None:
        tools = _python_tools(tmp_path)
        stub = tmp_path / "types.pyi"
        stub.write_text("def foo() -> int: ...\n")
        # The guard lets .pyi through; the outline runs and sees the stub.
        outline = tools["get_file_outline"](str(stub))
        assert [s["name"] for s in outline] == ["foo"]


class TestGuardScope:
    def test_find_symbol_takes_no_file_argument(self, tmp_path: Path) -> None:
        tools = _python_tools(tmp_path)
        # find_symbol searches by name; nothing to guard.
        result = tools["find_symbol"]("no_such_symbol_anywhere")
        assert isinstance(result, list)

    def test_set_root_takes_no_file_argument(self, tmp_path: Path) -> None:
        tools = _python_tools(tmp_path)
        result = tools["set_language_server_root"](str(tmp_path))
        assert result["root"] == str(tmp_path)


class TestSuffixDeclarations:
    def test_go_tracer_suffixes(self, tmp_path: Path) -> None:
        from marketplace.plugins.context_tools.extension.factory import _create_tracer

        tracer = _create_tracer(
            root=str(tmp_path), cache=CodeCache(":memory:"), language="go"
        )
        assert tracer.file_suffixes == (".go",)

    def test_python_tracer_suffixes(self, tmp_path: Path) -> None:
        from marketplace.plugins.context_tools.extension.factory import _create_tracer

        tracer = _create_tracer(
            root=str(tmp_path), cache=CodeCache(":memory:"), language="python"
        )
        assert tracer.file_suffixes == (".py", ".pyi")
