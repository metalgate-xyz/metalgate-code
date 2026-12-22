"""Cell execution engine, shared by local and sandboxed modes.

A cell is arbitrary Python plus one injected name, ``s`` (the
ContextSession). This module defines how a cell runs and how its
output is captured — nothing about *where* it runs:

- Local mode (no sandbox configured): the host-side tool calls
  :func:`run_cell` in-process, against a long-lived session that also
  carries the cross-cell variable namespace.
- Sandbox mode: this module is part of the flat runner bundle uploaded
  into the sandbox; the sandboxed entry point calls the same
  :func:`run_cell` with a fresh session per cell (no persistence —
  the accepted cost of running inside the fence).

Works like a notebook: statements execute with stdout captured; if the
last statement is an expression its ``repr`` is appended to the result.
Uncaught exceptions render as tracebacks in the result text — the tool
never raises, so the model always sees its error in-band.
"""

from __future__ import annotations

import ast
import io
import traceback
from contextlib import redirect_stdout
from typing import Any

_TRUNCATE_CHARS = 30_000
"""Result cap. Larger results are truncated with a marker; the model can
re-run a narrower cell (it has the raw API to do so)."""


def _format_value(value: Any) -> str:
    """Render a cell's last-expression value, tolerating hostile __repr__."""
    try:
        return repr(value)
    except Exception:  # noqa: BLE001 - hostile __repr__ is cell input
        return f"<unrepresentable {type(value).__name__}>"


def run_cell(session: Any, code: str, chunk_index: int = 1, chunk_count: int = 1) -> str:
    """Execute *code* with ``s = session`` in a fresh module namespace.

    The session keeps the REPL's *persistent* state (LSP clients,
    opened documents, and — when ``session._namespace`` is a dict, local
    mode — the cross-cell variables); the per-cell module namespace is a
    snapshot of it, so variables survive across cells but helper
    redefinitions from one cell never poison the next.

    Returns the captured stdout plus the last expression's repr, with a
    running cell index so the model can track multi-cell work. Never
    raises: an uncaught exception becomes part of the returned text.
    """
    header = f"[cell {chunk_index}/{chunk_count}]"
    stdout = io.StringIO()
    persistent: dict | None = getattr(session, "_namespace", None)
    if not isinstance(persistent, dict):
        persistent = None

    namespace: dict[str, Any] = {"__name__": "__code_context_repl__"}
    if persistent is not None:
        namespace.update(persistent)
    namespace["s"] = session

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

        if persistent is not None:
            persistent.clear()
            persistent.update(
                {
                    k: v
                    for k, v in namespace.items()
                    if not k.startswith("__") and k != "s"
                }
            )

        parts = [header]
        out_text = stdout.getvalue()
        if out_text:
            parts.append(out_text.rstrip("\n"))
        if has_value:
            parts.append(_format_value(value))
        result = "\n".join(parts)
        if not result.strip():
            result = f"{header} (no output)"
    except BaseException:  # noqa: BLE001 - cell errors surface in-band
        result = "\n".join(
            part
            for part in (header, stdout.getvalue().rstrip("\n"), traceback.format_exc(limit=8))
            if part
        )
        # Keep partial user state even after an error: the definitions
        # that ran before the failure are often what the next cell needs.
        if persistent is not None:
            persistent.update(
                {
                    k: v
                    for k, v in namespace.items()
                    if not k.startswith("__") and k != "s"
                }
            )
        if not result.strip():
            result = f"{header} (no output)"

    if len(result) > _TRUNCATE_CHARS:
        half = _TRUNCATE_CHARS // 2
        result = (
            result[:half]
            + "\n… [truncated; re-run with a narrower cell or print only "
            + "the fields you need] …\n"
            + result[-half:]
        )
    return result


def make_session(cwd: str) -> Any:
    """Build a ContextSession with the venv resolution wired in.

    Factored here so the in-process tool and the sandboxed entry point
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
