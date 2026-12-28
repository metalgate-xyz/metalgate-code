"""Cell execution engine, shared by local and sandboxed modes.

A cell is arbitrary Python plus one injected name, ``s`` (the
ContextSession). This module defines how a cell runs and how its
output is captured — nothing about *where* it runs:

- Local mode (no sandbox configured): the host-side tool calls
  :func:`run_cell` in-process, against a fresh session per cell.
- Sandbox mode: the same modules and the cell source are carried into
  the sandbox inside the ``execute()`` command line, exec'd in memory, and
  the sandbox bootstrap calls :func:`run_cell` with a fresh session.

Both modes are stateless: no cell's Python objects are visible to the
next cell, and no per-cell imports or redefinitions persist past the
``exec``.

Works like a notebook per cell: statements execute with stdout captured; if
the last statement is an expression its ``repr`` is appended to the result.
Uncaught exceptions render as tracebacks in the result text — the tool
returns them as content, so the agent reads its own error and continues.
"""

from __future__ import annotations

import ast
import io
import traceback
from contextlib import redirect_stdout
from typing import Any

def _format_value(value: Any) -> str:
    """Render a cell's last-expression value, tolerating hostile __repr__."""
    try:
        return repr(value)
    except Exception:  # noqa: BLE001 - hostile __repr__ is cell input
        return f"<unrepresentable {type(value).__name__}>"


def run_cell(session: Any, code: str, chunk_index: int = 1, chunk_count: int = 1) -> str:
    """Execute *code* with ``s = session`` in a fresh module namespace.

    The session holds the per-cell state (parsers and any LSP clients)
    for that cell's lifetime. The cell's module namespace starts empty
    except for ``s``, so variables and helper redefinitions from one
    call are never visible to the next.

    Returns the captured stdout plus the last expression's repr, with a
    running cell index so the model can track multi-cell work. Never
    raises: an uncaught exception becomes part of the returned text.
    """
    header = f"[cell {chunk_index}/{chunk_count}]"
    stdout = io.StringIO()

    namespace: dict[str, Any] = {"__name__": "__code_context_repl__", "s": session}

    try:
        tree = ast.parse(code, mode="exec")
        if not tree.body:
            return f"{header} (no output)"
        last_expr = None
        exec_body = tree.body
        if isinstance(tree.body[-1], ast.Expr):
            exec_body = tree.body[:-1]
            last_expr = ast.Expression(tree.body[-1].value)

        value: Any = None
        has_value = False
        if exec_body:
            exec_tree = ast.Module(body=exec_body, type_ignores=[])
            code_obj = compile(exec_tree, "<cell>", "exec")
            with redirect_stdout(stdout):
                exec(code_obj, namespace)  # noqa: S102 - the REPL itself
        if last_expr is not None:
            code_obj = compile(last_expr, "<cell>", "eval")
            with redirect_stdout(stdout):
                value = eval(code_obj, namespace)
            has_value = True

        parts = [header]
        out_text = stdout.getvalue()
        if out_text:
            parts.append(out_text.rstrip("\n"))
        if has_value:
            parts.append(_format_value(value))
        result = "\n".join(parts)
        if not result.strip():
            result = f"{header} (no output)"
    except BaseException:  # noqa: BLE001 - cell errors surface as result text
        result = "\n".join(
            part
            for part in (header, stdout.getvalue().rstrip("\n"), traceback.format_exc(limit=8))
            if part
        )
        if not result.strip():
            result = f"{header} (no output)"

    return result


def make_session(cwd: str) -> Any:
    """Build a ContextSession with the venv resolution wired in.

    Factored here so the in-process tool and the sandbox bootstrap
    construct the session identically, differing only in process
    ownership. ``ty`` is located through the venv bin dir because
    uv-created venvs are not auto-activated (ty is not on PATH even
    though it sits next to sys.executable).
    """
    import sys
    from pathlib import Path

    from session import ContextSession

    exe = Path(sys.executable)
    venv_bin = str(exe.parent) if exe.parent.name in ("bin", "Scripts") else None
    return ContextSession(
        cwd,
        python_path=sys.executable,
        venv_bin=venv_bin,
    )
