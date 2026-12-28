"""dcode extension factory for the code context REPL.

Registers one tool, ``code_context_repl(code)``, exposing tree-sitter
and the language servers (ty, gopls). See the package docstring
for the security model: cells run at exactly the trust level of the
``execute`` tool — in-process when no sandbox is configured, and
inside the session's own sandbox when one is.

Nothing here is language-specific: the tool surface is identical
for every language in the registry (:mod:`ts_registry`), and the model
does the result interpretation.

The tool is registered as an explicit LangChain tool (see
:func:`extension`), with ``handle_tool_error`` set: failures raise
``ToolException`` and reach the model as error messages with
``status="error"`` rather than propagating out of the tool.
"""

from __future__ import annotations

import asyncio
import os
import traceback
from pathlib import Path
from typing import TYPE_CHECKING

from langchain_core.tools import ToolException, tool

if TYPE_CHECKING:
    from deepagents_code.extensions import ExtensionAPI

_SANDBOX_TYPE_VAR = "DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE"


def _package_dir() -> Path:
    """Directory holding the runner modules (this module's package)."""
    return Path(__file__).resolve().parent


class _LocalRunner:
    """In-process cell runner for unsandboxed sessions.

    One fresh ContextSession per cell, same trust level as the ``execute``
    tool on a local-shell launch — the only configuration this class is
    used in. No cross-cell state, matching the sandboxed path: the model
    cannot rely on variables or on warm LSP servers surviving a call.
    """

    def __init__(self, cwd: str) -> None:
        import runner as runner_mod

        self._runner = runner_mod
        self._cwd = cwd

    def run_cell(self, code: str) -> str:
        session = self._runner.make_session(self._cwd)
        try:
            return self._runner.run_cell(session, code)
        finally:
            session.stop()

    def stop(self) -> None:
        # No session is held between calls, so nothing to release.
        return


class _SandboxedRunner:
    """Per-cell runner for sandboxed sessions.

    Reconnects once (lazily) to the session's sandbox and carries every
    cell plus the runner modules into the sandbox in the command line that
    ``execute()`` runs; nothing is written into the project for the REPL.
    Each cell is a fresh process; each cell is isolated.
    """

    def __init__(self, cwd: str) -> None:
        self._cwd = cwd
        self._backend = None

    def run_cell(self, code: str) -> str:
        import sandbox_dispatch

        if self._backend is None:
            # Raises on any reconnect failure — never downgrades to
            # unsandboxed execution for a sandboxed session.
            backend = sandbox_dispatch.active_sandbox()
            if backend is None:
                raise RuntimeError(
                    "this session is configured with a sandbox but the "
                    "sandbox backend could not be reconnected; refusing to "
                    "run the cell without the sandbox"
                )
            self._backend = backend
        return sandbox_dispatch.run_cell_sandboxed(
            self._backend,
            code,
            package_dir=_package_dir(),
            session_root=self._cwd,
        )

    def stop(self) -> None:
        # The sandbox is owned by the dcode session, not this plugin: it
        # stays alive for `execute` regardless. Nothing to release.
        return


async def extension(api: ExtensionAPI) -> None:
    """Register ``code_context_repl`` for this session."""
    cwd = str(api.cwd)
    sandbox_type = os.environ.get(_SANDBOX_TYPE_VAR)

    if sandbox_type and sandbox_type not in ("", "none"):
        executor = _SandboxedRunner(cwd)
    else:
        # Session construction only does venv discovery, but keep the
        # event loop clean; session construction does blocking I/O.
        executor = await asyncio.to_thread(_LocalRunner, cwd)

    @tool
    def code_context_repl(code: str) -> str:
        """Run a Python cell with code-context helpers (tree-sitter + LSP).

        One object is pre-bound:

          s — code context session:
              s.parse(file)        tree-sitter tree (0-based points)
              s.dump(node)         generic node → dict rendering
              s.open(file)         read + idempotent server did_open
              s.lsp(file_or_lang)  raw LSP client (0-based positions)
              s.read(file)         file text
              s.set_root(path)     retarget language servers
              s.info()             full docs and recipes

        Start with ``print(s.info())``. Typical pattern: parse to find
        the definition line, open the file, then one LSP call
        (definition / references / hover / workspace_symbol) per fact
        you need; batch several queries into a single cell.

        Each cell is isolated: variables and LSP state do not carry
        across calls. Batch related queries into one cell.

        Returns captured stdout plus the last expression's repr. Exceptions
        in the cell come back as traceback text in the result. If the runner
        itself fails (for example the sandbox is misconfigured), the tool
        reports the failure.

        URIs passed to LSP calls are ``file://`` + absolute path.
        """
        try:
            return executor.run_cell(code)
        except Exception as exc:
            tb = traceback.format_exc(limit=6)
            raise ToolException(f"code_context_repl failed:\n{tb}") from exc

    # ToolException raised by the tool must become a `ToolMessage` with
    # status="error". `handle_tool_error` is a BaseTool field, so it is
    # set on the tool instance, not passed to the decorator.
    code_context_repl = code_context_repl.model_copy(
        update={"handle_tool_error": True}
    )
    api.register_tool(code_context_repl)
    api.on_shutdown(executor.stop)
