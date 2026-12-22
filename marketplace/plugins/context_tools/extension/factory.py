"""dcode extension factory for the code context REPL.

Registers one tool, ``code_context_repl(code)``, exposing tree-sitter
and the language servers (ty, gopls) as-is. See the package docstring
for the security model: cells run at exactly the trust level of the
``execute`` tool — in-process when no sandbox is configured, and
through the session's own sandbox backend (same fence, same scrubbed
environment) when one is.

Unlike the old seven wrapped tools, nothing here is language-specific:
the tool surface is identical for every language in the registry
(:mod:`ts_registry`), and the model does the result interpretation the
per-language tracers used to hardcode.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deepagents_code.extensions import ExtensionAPI

#: Result cap, matching runner._TRUNCATE_CHARS, applied on both paths —
#: sandboxed cells return combined execute output which can exceed it.
_MAX_RESULT_CHARS = 30_000

_SANDBOX_TYPE_VAR = "DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE"


def _truncate(text: str) -> str:
    if len(text) <= _MAX_RESULT_CHARS:
        return text
    half = _MAX_RESULT_CHARS // 2
    return (
        text[:half]
        + "\n… [truncated; re-run with a narrower cell or print only the "
        + "fields you need] …\n"
        + text[-half:]
    )


def _package_dir() -> Path:
    """Directory holding the bundle files (this module's package)."""
    return Path(__file__).resolve().parent


class _LocalRunner:
    """In-process cell runner for unsandboxed sessions.

    Holds one persistent ContextSession: LSP clients stay alive across
    calls and the cell variable namespace persists. Unfenced — the same
    trust level as the ``execute`` tool on a local-shell launch, which
    is the only configuration this class is used in.
    """

    def __init__(self, cwd: str) -> None:
        import runner as runner_mod

        self._runner = runner_mod
        self._session = runner_mod.make_session(cwd)
        self._session._namespace = {}  # persistent cross-cell namespace

    def run_cell(self, code: str) -> str:
        return self._runner.run_cell(self._session, code)

    def stop(self) -> None:
        self._session.stop()


class _SandboxedRunner:
    """Per-cell fenced runner for sandboxed sessions.

    Reconnects once (lazily) to the session's sandbox and uploads the
    bundle per call; every cell executes through ``backend.execute()``,
    i.e. inside the same fence as the ``execute`` tool. No persistent
    process and no cross-cell namespace — accepted cost of the fence
    (a single cell can batch many LSP queries).
    """

    def __init__(self, cwd: str) -> None:
        self._cwd = cwd
        self._backend = None

    def run_cell(self, code: str) -> str:
        import sandbox_dispatch

        if self._backend is None:
            # Raises on any reconnect failure — never downgrades to
            # unfenced execution for a sandboxed session.
            backend = sandbox_dispatch.active_sandbox()
            if backend is None:
                raise RuntimeError(
                    "this session is configured with a sandbox but the "
                    "sandbox backend could not be reconnected; refusing to "
                    "run the cell unfenced"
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
        # event loop clean the way the old factory did for its setup.
        executor = await asyncio.to_thread(_LocalRunner, cwd)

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

        Variables persist across calls when cells run in-process
        (unsandboxed sessions); under a sandbox each cell is isolated,
        so batch related queries into one cell.

        Returns captured stdout plus the last expression's repr. Errors
        surface as traceback text in the result, not as tool failures.
        """
        try:
            return _truncate(executor.run_cell(code))
        except Exception:  # noqa: BLE001 - tool errors surface in-band
            import traceback

            tb = traceback.format_exc(limit=6)
            return f"ERROR (runner):\n{tb}"

    api.register_tool(code_context_repl)
    api.on_shutdown(executor.stop)
