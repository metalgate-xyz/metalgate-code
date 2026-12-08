"""Sandbox awareness extension for the Linux bubblewrap sandbox.

Registers a middleware that appends bubblewrap-specific guidance to the
system message on every model call, but only when the server actually runs
under the bubblewrap sandbox. The activation signal is
DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE, the env var the app passes to the
server subprocess with the provider name. Extensions load in that same
server process, so the check is a plain environment lookup at extension()
time.
"""

from __future__ import annotations

import os
from typing import Any

from deepagents_code._env_vars import SERVER_ENV_PREFIX
from deepagents_code.extensions import ExtensionAPI
from langchain.agents.middleware.types import AgentMiddleware, ModelRequest
from langchain_core.messages import SystemMessage

SANDBOX_NAME = "bubblewrap"

GUIDANCE = """

### Sandbox: bubblewrap (Linux)

Your commands run inside a bubblewrap mount namespace, not directly on
the user's machine. The project directory is mounted read-write; system
trees read-only; everything else under the home directory was never
mounted and does not exist from inside. The kernel enforces this
identically on every retry.

Rules:

1. No Docker, no nested sandbox: a process already inside a user
namespace cannot fence itself again. The sandbox packages' own test
suites cannot run inside; tell the user to run such work outside the
sandbox.

2. An unexpected denial ("Operation not permitted") or a "No such file
or directory" for a path that exists on the host means that path was
not in the mount list when the sandbox was designed. Stop and report
it; propose the two remedies: add it to read_paths under
[sandboxes.providers.bubblewrap.params] in ~/.deepagents/config.toml,
or run that command outside the sandbox. Never retry variants of the
failing command hoping one slips through.

3. Scratch and large tool output go to $TMPDIR, not the project. /tmp
inside the sandbox is a per-instance temp directory shared by all your
commands, so writing /tmp directly works; $TMPDIR points there too.
Clean up when done.

4. Only the project directory is fully writable. Under the home
directory, only the project, a fixed set of toolchain paths, and
user-configured read_paths are mounted; everything else (including
~/.ssh and ~/.aws) does not exist. Writable caches are limited to the
tool dirs compilers and language servers need (Go build cache, gopls,
cargo registry, uv cache, ~/go, nix store); other tool mounts are
read-only.

5. Commands see a scrubbed environment: PATH, HOME, TMPDIR, SHELL,
LANG. API keys are deliberately absent; a command failing
authentication on a missing key is expected, not a bug to work around.

6. System files are read-only: install dependencies into the project,
not system-wide. Network is on unless a socket operation is denied; that
means it was disabled, do not retry.
"""


class BubblewrapGuidanceMiddleware(AgentMiddleware):
    """Append bubblewrap sandbox guidance to the system message on every call."""

    name = "bubblewrap_sandbox_guidance"

    def wrap_model_call(self, request: ModelRequest, handler: Any) -> Any:
        return handler(request.override(system_message=self._system_message(request)))

    async def awrap_model_call(self, request: ModelRequest, handler: Any) -> Any:
        return await handler(
            request.override(system_message=self._system_message(request))
        )

    @staticmethod
    def _system_message(request: ModelRequest) -> SystemMessage:
        if request.system_message is None:
            return SystemMessage(content=[{"type": "text", "text": GUIDANCE}])
        return SystemMessage(
            content=[
                *request.system_message.content_blocks,
                {"type": "text", "text": GUIDANCE},
            ]
        )


async def extension(api: ExtensionAPI) -> None:
    """Register bubblewrap guidance only when the server runs under bwrap."""
    active = os.environ.get(f"{SERVER_ENV_PREFIX}SANDBOX_TYPE")
    if active == SANDBOX_NAME:
        api.register_middleware(BubblewrapGuidanceMiddleware())
