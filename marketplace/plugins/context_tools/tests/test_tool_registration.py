"""Tests for tool registration and execution-mode selection.

The REPL is language-generic: languages route per file at call
time (see ts_registry), so the factory registers the tool
unconditionally. What remains session-dependent is the execution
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


@pytest.mark.parametrize(
    "marker",
    ["pyproject.toml", "go.mod", "main.py", "Cargo.toml"],
)
def test_registers_single_tool_for_any_root(tmp_path, marker):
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
    assert api.tools[0].name == "code_context_repl"
    assert api.tools[0].handle_tool_error is True
    assert len(api.shutdown_hooks) == 1



def _call(tool, code: str, *, tool_call_id: str = "call-1"):
    """Invoke a tool the way ToolNode does, as a tool call, so the
    returned ToolMessage carries the status the harness writes."""
    return tool.invoke(
        {
            "type": "tool_call",
            "name": tool.name,
            "args": {"code": code},
            "id": tool_call_id,
        }
    )


def test_local_mode_runs_cell_in_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
    (tmp_path / "main.py").write_text("print('hi')\n")
    api = _RecordingApi(str(tmp_path))

    asyncio.run(factory.extension(api))

    tool = api.tools[0]
    result = _call(tool, "2 + 3")
    assert result.status == "success"
    assert "5" in result.content

def test_local_mode_is_stateless_across_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
    api = _RecordingApi(str(tmp_path))

    asyncio.run(factory.extension(api))

    tool = api.tools[0]
    _call(tool, "tmp_marker = 'yes'")
    result = _call(tool, "'tmp_marker' in dir()")
    assert result.status == "success"
    assert "False" in result.content

def test_cell_exception_is_ordinary_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A cell that raises is managed by the agent: traceback comes
    # back as the tool's output text, not as an error message.
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
    api = _RecordingApi(str(tmp_path))

    asyncio.run(factory.extension(api))

    tool = api.tools[0]
    result = _call(tool, "1/0")
    assert result.status == "success"
    assert "ZeroDivisionError" in result.content

def test_sandbox_env_with_unresolvable_provider_fails_loudly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # dcode resolves its profile at import time; use an empty profile
    # so the test does not depend on what DEEPAGENTS_HOME points at.
    monkeypatch.setenv("DEEPAGENTS_HOME", str(tmp_path / "profile"))
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "__no_such_provider__")
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_ID", raising=False)
    (tmp_path / "main.py").write_text("print('hi')\n")
    api = _RecordingApi(str(tmp_path))

    asyncio.run(factory.extension(api))

    tool = api.tools[0]
    result = _call(tool, "2 + 3")
    assert result.status == "error"
    assert "[cell 1/1]" not in result.content  # no unsandboxed fallback execution

def test_sandboxed_bootstrap_runs_cell_in_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The in-memory bootstrap execs the runner modules and the cell
    # from the command line inside the sandboxed process. Simulate
    # the sandbox with a backend double whose ``execute`` feeds the
    # command line to a plain subprocess on the host.
    import shlex
    import subprocess

    import sandbox_dispatch

    monkeypatch.setenv("DEEPAGENTS_HOME", str(tmp_path / "profile"))
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "__no_such_provider__")
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_ID", raising=False)

    class _FakeBackend:
        def execute(self, command: str, *, timeout: int | None = None):
            proc = subprocess.run(
                ["sh", "-c", f"cd {shlex.quote(str(tmp_path))} && {command}"],
                capture_output=True,
                timeout=timeout or 300,
                check=False,
            )
            from types import SimpleNamespace

            return SimpleNamespace(
                exit_code=proc.returncode,
                output=(proc.stdout + proc.stderr).decode(
                    "utf-8", errors="replace"
                ),
            )

    backend = _FakeBackend()
    out = sandbox_dispatch.run_cell_sandboxed(
        backend,
        "2 + 3",
        package_dir=Path(sandbox_dispatch.__file__).resolve().parent,
        session_root=str(tmp_path),
    )
    assert "5" in out
    assert "[cell 1/1]" in out

    with pytest.raises(RuntimeError, match="unknown sandbox provider"):
        sandbox_dispatch.active_sandbox()



def test_supported_languages():
    assert set(LANGUAGES) == {"python", "go"}

def test_every_spec_has_lsp_and_grammar():
    for spec in LANGUAGES.values():
        assert spec.language_id
        assert spec.file_suffixes
        assert spec.ts_module
        assert callable(spec.make_lsp)
