"""Tests for tool registration and execution-mode selection.

The REPL is language-generic: languages route per file at call time
(see ts_registry), so the factory registers the tool unconditionally —
unlike the old tracer plugin, which registered nothing for projects it
could not classify. What remains session-dependent is the execution
mode: sandboxed when the dcode session runs under a sandbox backend,
in-process otherwise.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extension"))

import factory
from ts_registry import LANGUAGES


class _RecordingApi:
    """Minimal ExtensionAPI double capturing registrations."""

    def __init__(self, cwd: str) -> None:
        self.cwd = Path(cwd)
        self.tools: list = []
        self.shutdown_hooks: list = []

    def register_tool(self, tool) -> None:
        self.tools.append(tool)

    def on_shutdown(self, hook) -> None:
        self.shutdown_hooks.append(hook)


class TestRegistration:
    @pytest.mark.parametrize(
        "marker",
        ["pyproject.toml", "go.mod", "main.py", "Cargo.toml"],
    )
    def test_registers_single_tool_for_any_root(self, tmp_path, marker):
        # Language-gated registration is gone by design: routing happens
        # per file at call time, so the tool registers unconditionally.
        if marker == "main.py":
            (tmp_path / marker).write_text("print('hi')\n")
        elif marker == "go.mod":
            (tmp_path / marker).write_text("module example.com/foo\n")
        elif marker == "Cargo.toml":
            (tmp_path / marker).write_text("[package]\nname = 'x'\n")
        else:
            (tmp_path / marker).write_text("")
        api = _RecordingApi(str(tmp_path))

        asyncio.run(factory.extension(api))

        assert len(api.tools) == 1
        assert api.tools[0].__name__ == "code_context_repl"
        assert len(api.shutdown_hooks) == 1


class TestExecutionModeSelection:
    def test_local_mode_runs_cell_in_process(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
        (tmp_path / "main.py").write_text("print('hi')\n")
        api = _RecordingApi(str(tmp_path))

        asyncio.run(factory.extension(api))

        tool = api.tools[0]
        result = tool("2 + 3")
        assert "5" in result

    def test_local_mode_persists_across_calls(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
        api = _RecordingApi(str(tmp_path))

        asyncio.run(factory.extension(api))

        tool = api.tools[0]
        tool("persisted = 'yes'")
        result = tool("persisted")
        assert "yes" in result or "True" in result

    def test_sandbox_env_selects_sandboxed_runner(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
        # A provider that cannot resolve keeps the test deterministic and
        # cheap: the runner must fail loudly on reconnect and never fall
        # back to unfenced in-process execution.
        monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "__no_such_provider__")
        monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_ID", raising=False)
        (tmp_path / "main.py").write_text("print('hi')\n")
        api = _RecordingApi(str(tmp_path))

        asyncio.run(factory.extension(api))

        tool = api.tools[0]
        result = tool("2 + 3")
        assert result.startswith("ERROR")
        assert "[cell 1/1]" not in result  # no unfenced fallback execution


class TestRegistryContents:
    def test_supported_languages(self):
        assert set(LANGUAGES) == {"python", "go"}

    def test_every_spec_has_lsp_and_grammar(self):
        for spec in LANGUAGES.values():
            assert spec.language_id
            assert spec.file_suffixes
            assert spec.ts_module
            assert callable(spec.make_lsp)
