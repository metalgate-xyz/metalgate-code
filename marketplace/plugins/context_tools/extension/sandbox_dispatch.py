"""Execution backend for code_context_repl cells: sandbox parity with `execute`.

Two modes, chosen by the dcode session's own configuration:

- **No sandbox** — the dcode process itself runs without a sandbox on the host
  (its `execute` tool is a local shell). Cells run in-process here,
  equally unsandboxed: identical security level to `execute`.
- **Sandbox active** — dcode passed the sandbox provider name and id to
  the server process via environment variables (the same signal the
  sandbox-awareness plugins read). We reconnect to *that* sandbox through
  the public registry/factory API by id and run each cell through its
  `execute()`: the same sandbox, the same scrubbed environment, the same
  per-command process lifetime as the built-in `execute` tool. There is
  no unsandboxed fallback in this mode.

The runner modules and the cell source are carried into the sandbox in the
command line itself. No files are written for the REPL machinery, and no
interpreter or cell file is uploaded: the bootstrap decodes both from
argv and execs them in memory. Output returns as the command's combined
stdout/stderr.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deepagents.backends.protocol import SandboxBackendProtocol

#: Env var names dcode uses to tell the server process about the sandbox.
#: Mirrors deepagents_code._env_vars.SERVER_ENV_PREFIX + these suffixes.
_SANDBOX_TYPE_VAR = "DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE"
_SANDBOX_ID_VAR = "DEEPAGENTS_CODE_SERVER_SANDBOX_ID"
_RUNNER_MODULES = (
    "ts_registry",
    "lsp_base",
    "ty_lsp_client",
    "gopls_lsp_client",
    "session",
    "runner",
)
"""Runner modules exec'd inside the sandbox, in dependency order."""

_BOOTSTRAP = """
import base64
import json
import sys
import types

payload = json.loads(base64.b64decode(sys.argv[2]).decode())


def _load(name):
    if name in sys.modules:
        return sys.modules[name]
    module = types.ModuleType(name)
    sys.modules[name] = module
    module.__name__ = name
    module.__package__ = ""
    module.__file__ = f"<memory_repl:{name}.py>"
    exec(compile(payload[name], module.__file__, "exec"), module.__dict__)
    return module


for _name in sys.argv[3].split(","):
    _load(_name)

runner = sys.modules["runner"]
session = runner.make_session(sys.argv[1])
try:
    cell = base64.b64decode(sys.argv[4]).decode()
    print(runner.run_cell(session, cell))
finally:
    session.stop()
"""


def _runner_payload(package_dir: Path) -> bytes:
    """Read the runner modules and encode them for the command line."""
    modules = {}
    for name in _RUNNER_MODULES:
        path = package_dir / f"{name}.py"
        if not path.is_file():
            msg = f"runner module missing from plugin package: {path}"
            raise RuntimeError(msg)
        modules[name] = path.read_text(encoding="utf-8")
    return base64.b64encode(json.dumps(modules).encode())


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
    executing model code without the sandbox.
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

    The runner modules and the cell source are carried in the command
    line; the sandboxed bootstrap execs them in memory. Nothing is
    written into the project or uploaded as a separate file.

    Output is the command's combined stdout/stderr with a trailing
    exit-code marker on failure; the caller surfaces it as-is.
    """
    package_dir = Path(package_dir)
    modules_b64 = _runner_payload(package_dir)
    cell_b64 = base64.b64encode(code.encode())
    module_order = ",".join(_RUNNER_MODULES)

    import sys

    args = [
        sys.executable,
        "-c",
        _BOOTSTRAP,
        session_root,
        modules_b64.decode(),
        module_order,
        cell_b64.decode(),
    ]
    cmd = " ".join(shlex.quote(arg) for arg in args)
    argv_bytes = len(cmd.encode())
    try:
        arg_max = os.sysconf("SC_ARG_MAX")
    except (ValueError, OSError, AttributeError):
        arg_max = -1
    if arg_max != -1 and argv_bytes > arg_max:
        msg = (
            f"cell is too large for one process invocation on this OS "
            f"({argv_bytes} bytes of argv; SC_ARG_MAX is {arg_max})"
        )
        raise RuntimeError(msg)

    response = backend.execute(cmd, timeout=300)
    exit_code = response.exit_code
    out = response.output or ""
    if exit_code not in (0, None):
        out += f"\n[runner exited {exit_code}]"
    return out or "(no output)"


def is_sandboxed() -> bool:
    """True when this dcode session runs with a sandbox backend."""
    return active_sandbox() is not None
