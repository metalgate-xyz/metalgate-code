"""Execution backend for code_context_repl cells: sandbox parity with `execute`.

Two modes, chosen by the dcode session's own configuration:

- **No sandbox** — the dcode process itself runs unfenced on the host
  (its `execute` tool is a local shell). Cells run in-process here,
  equally unfenced: identical security level to `execute`.
- **Sandbox active** — dcode passed the sandbox provider name and id to
  the server process via environment variables (the same signal the
  sandbox-awareness plugins read). We reconnect to *that* sandbox through
  the public registry/factory API by id and run each cell through its
  `execute()`: the same fence (seatbelt profile / bwrap namespaces /
  provider VM), the same scrubbed environment, the same per-command
  process lifetime as the built-in `execute` tool. There is no unfenced
  fallback in this mode.

The runner bundle (this package, minus the host-side factory) is
uploaded into the sandbox through the sandbox backend's own
`upload_files` API — the documented way to move files into a sandbox —
and cells run as `python runner.py <cell-file>` inside the fence, with
the cell source itself uploaded the same way. Output returns as the
command's combined stdout/stderr, so the model sees LSP/tree-sitter
results that were produced *inside* the boundary.

Session persistence is intentionally absent in sandbox mode: each cell
is a fresh process. Substituting a persistent daemon would require
keeping a process alive across backend calls, which the local sandbox
backends do not offer — accepted cost per the design decision; a single
cell can batch many LSP queries, and tree-sitter-only cells pay nothing.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deepagents.backends.protocol import SandboxBackendProtocol

#: Env var names dcode uses to tell the server process about the sandbox.
#: Mirrors deepagents_code._env_vars.SERVER_ENV_PREFIX + these suffixes.
_SANDBOX_TYPE_VAR = "DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE"
_SANDBOX_ID_VAR = "DEEPAGENTS_CODE_SERVER_SANDBOX_ID"

_BUNDLE_FILES = (
    "__init__.py",
    "ts_registry.py",
    "session.py",
    "runner.py",
    "cell_runner_main.py",
    "lsp_base.py",
    "ty_lsp_client.py",
    "gopls_lsp_client.py",
)
"""Files uploaded into the sandbox as the runner bundle. The bundle is a
flat directory, and the modules import each other by plain sibling name
(``import session``), which works because cell_runner_main.py puts its
own directory on sys.path — the in-tree package gets the same layout by
loading these modules as top-level names at import time."""

_REMOTE_BASE = ".metalgate/code_repl"
"""Where the bundle and cell files land inside the sandbox. The project
directory is writable inside every dcode sandbox (it is the fence's
designed write surface), so this works under seatbelt, bwrap, and the
remote providers alike."""


def active_sandbox() -> SandboxBackendProtocol | None:
    """Reconnect to the session's sandbox, or return None when local.

    Resolution mirrors what the session itself did to get its backend:
    the provider class from the public ``SandboxRegistry``, then
    ``get_or_create(sandbox_id=...)`` with the id the session created.
    The cell therefore lands in the *same* sandbox instance `execute`
    uses — same profile, same scrubbed environment, same writable
    surface — and this code never owns the lifecycle (no delete, no
    context-manager teardown). ``create_sandbox`` is deliberately not
    used: it is a context *managing* the sandbox's lifetime.

    Any failure here is fatal for the cell (raised upward), never
    silently downgraded to local: a sandbox session must not end up
    executing model code unfenced.
    """
    sandbox_type = os.environ.get(_SANDBOX_TYPE_VAR)
    if not sandbox_type or sandbox_type in ("", "none"):
        return None
    sandbox_id = os.environ.get(_SANDBOX_ID_VAR)

    from deepagents_code.integrations.sandbox_registry import SandboxRegistry

    registry = SandboxRegistry.load()
    metadata = registry.get_metadata(sandbox_type)
    if metadata is None:
        raise RuntimeError(
            f"unknown sandbox provider {sandbox_type!r}; known: "
            f"{', '.join(registry.available_providers())}"
        )
    if sandbox_id and not metadata.supports_sandbox_id:
        raise RuntimeError(
            f"sandbox provider {sandbox_type!r} does not support reconnecting "
            f"by id; the code REPL cannot run inside this session's sandbox"
        )
    provider = registry.create_provider(sandbox_type)
    return provider.get_or_create(sandbox_id=sandbox_id)


def run_cell_sandboxed(
    backend: SandboxBackendProtocol,
    code: str,
    *,
    package_dir: Path | str,
    session_root: str,
) -> str:
    """Run one cell inside the sandbox and return its output.

    Uploads the runner bundle (small; idempotent re-upload is cheaper
    than tracking what changed) and the cell source, then executes
    ``python cell_runner_main.py <root>`` through the backend's
    ``execute``. Output is the command's combined stdout/stderr with a
    trailing exit-code marker on failure; the caller surfaces it as-is.
    """
    package_dir = Path(package_dir)
    uploads = [
        (f"{_REMOTE_BASE}/{name}", (package_dir / name).read_bytes())
        for name in _BUNDLE_FILES
    ]
    cell_remote = f"{_REMOTE_BASE}/cell.py"
    uploads.append((cell_remote, code.encode("utf-8")))
    responses = backend.upload_files(uploads)
    failed = [r for r in responses if getattr(r, "error", None)]
    if failed:
        details = "; ".join(f"{r.path}: {r.error}" for r in failed)
        raise RuntimeError(f"failed to upload REPL bundle into sandbox: {details}")

    # The session root is the same directory the sandbox treats as the
    # project (for local sandboxes: the launch dir, identical to the
    # host path; for remote providers: wherever the project was set up).
    # The interpreter is the dcode process's own: the runner needs the
    # packages of the venv dcode runs in (tree-sitter grammars, the LSP
    # client's deps). The seatbelt/bwrap profiles re-allow that venv for
    # reads/exec, so interpreter + site-packages work inside the fence.
    import sys

    cmd = (
        f"mkdir -p '{_REMOTE_BASE}' && "
        f"'{sys.executable}' '{_REMOTE_BASE}/cell_runner_main.py' '{session_root}' 2>&1"
    )
    response = backend.execute(cmd, timeout=300)
    exit_code = response.exit_code
    out = response.output or ""
    if exit_code not in (0, None):
        out += f"\n[runner exited {exit_code}]"
    return out or "(no output)"


def is_sandboxed() -> bool:
    """True when this dcode session runs with a sandbox backend."""
    return active_sandbox() is not None
