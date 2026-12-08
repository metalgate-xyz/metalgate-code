"""Local sandbox support for dcode.

In sandbox mode dcode core installs no artifact routes, so the offload
middleware addresses its writes to the literal paths /conversation_history
and /large_tool_results (the composite backend's artifacts_root defaults to
"/"). On a remote sandbox those paths exist inside the sandbox. On a local
fence (seatbelt, bubblewrap) they cannot: the writes are denied (seatbelt)
or aimed at a nonexistent mount point (bubblewrap), and compaction
archives, large tool results, and offloaded media are silently lost.

This extension registers backend routes that carry those two prefixes to
the real directories under $DEEPAGENTS_HOME, the same place local mode puts
them, so the artifact writes happen host-side and never cross the fence.
Routes are registered only when the active sandbox is a local fence;
local mode and remote sandboxes keep their own behavior.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from deepagents.backends.filesystem import FilesystemBackend
from deepagents.backends.protocol import (
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileDownloadResponse,
    FileUploadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents_code._env_vars import SERVER_ENV_PREFIX
from deepagents_code.extensions import ExtensionAPI

SANDBOX_NAMES = ("seatbelt", "bubblewrap")

OFFLOAD_ROUTE_SPECS = (
    ("/conversation_history/", "conversation_history"),
    ("/large_tool_results/", "large_tool_results"),
)


class _HostOffloadBackend(BackendProtocol):
    """Route unit delegating every operation to a virtual-rooted filesystem backend.

    dcode rejects backend routes mounting a FilesystemBackend in sandbox mode
    (deepagents_code.extensions.hosting.validate_backend_route), because the
    agent could browse host paths through it. This wrapper is a separate
    BackendProtocol that owns one FilesystemBackend rooted at a single offload
    directory, so the only host paths reachable through it are that directory,
    which local mode exposes to the agent at the same location anyway.
    """

    def __init__(self, root: Path) -> None:
        self._fs = FilesystemBackend(root_dir=root, virtual_mode=True)

    def ls(self, path: str) -> LsResult:
        return self._fs.ls(path)

    async def als(self, path: str) -> LsResult:
        return await self._fs.als(path)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return self._fs.read(file_path, offset, limit)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return await self._fs.aread(file_path, offset, limit)

    def write(self, file_path: str, content: str) -> WriteResult:
        return self._fs.write(file_path, content)

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        return await self._fs.awrite(file_path, content)

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:
        return self._fs.edit(file_path, old_string, new_string, replace_all)

    async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:
        return await self._fs.aedit(file_path, old_string, new_string, replace_all)

    def delete(self, file_path: str) -> DeleteResult:
        return self._fs.delete(file_path)

    async def adelete(self, file_path: str) -> DeleteResult:
        return await self._fs.adelete(file_path)

    def grep(self, pattern: str, path: str | None = None, glob: str | None = None, **kwargs: Any) -> GrepResult:
        return self._fs.grep(pattern, path, glob, **kwargs)

    async def agrep(self, pattern: str, path: str | None = None, glob: str | None = None, **kwargs: Any) -> GrepResult:
        return await self._fs.agrep(pattern, path, glob, **kwargs)

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        return self._fs.glob(pattern, path)

    async def aglob(self, pattern: str, path: str | None = None) -> GlobResult:
        return await self._fs.aglob(pattern, path)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return self._fs.upload_files(files)

    async def aupload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return await self._fs.aupload_files(files)

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return self._fs.download_files(paths)

    async def adownload_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return await self._fs.adownload_files(paths)


def _profile_home() -> Path:
    raw = os.environ.get("DEEPAGENTS_HOME")
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".deepagents").resolve()


def _routes(home: Path) -> list[tuple[str, _HostOffloadBackend]]:
    """Build the offload backend routes rooted at `home`."""
    routes = []
    for prefix, dirname in OFFLOAD_ROUTE_SPECS:
        root = home / dirname
        root.mkdir(parents=True, exist_ok=True)
        routes.append((prefix, _HostOffloadBackend(root)))
    return routes


async def extension(api: ExtensionAPI) -> None:
    """Register offload routes when the server runs under a local sandbox."""
    active = os.environ.get(f"{SERVER_ENV_PREFIX}SANDBOX_TYPE")
    if active in SANDBOX_NAMES:
        for prefix, backend in _routes(_profile_home()):
            api.register_backend_route(prefix, backend)
