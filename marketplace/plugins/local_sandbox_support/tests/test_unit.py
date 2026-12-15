"""Tests for the local sandbox support extension.

Behavior under test: when dcode runs under a local sandbox (seatbelt or
bubblewrap), the extension registers backend routes that carry the offload
middleware's artifact writes (/conversation_history, /large_tool_results,
and the media subdir under it) to the real directories in $DEEPAGENTS_HOME,
instead of letting them fall through to the sandbox backend where they
are denied by the fence and silently lost. Without a local sandbox the
extension registers nothing: local mode already installs those routes.
"""

from __future__ import annotations

import local_sandbox_support as lss
import pytest
from deepagents.backends.composite import CompositeBackend
from deepagents.backends.filesystem import FilesystemBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents_code.extensions.api import ExtensionAPI, ExtensionMode
from deepagents_code.extensions.discovery import SourceInfo
from deepagents_code.extensions.registry import ExtensionRegistry, SourceScope


@pytest.fixture(autouse=True)
def _clean_sandbox_env(monkeypatch):
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)
    yield
    monkeypatch.delenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", raising=False)


def _make_api(tmp_path):
    registry = ExtensionRegistry()
    api = ExtensionAPI(
        registry,
        SourceInfo(
            path=tmp_path / "local_storage.py",
            is_package=False,
            source_id="local_sandbox_support@test",
            scope=SourceScope.TEMPORARY,
            version="0.1.0",
        ),
        cwd=tmp_path,
        mode=ExtensionMode.HEADLESS,
    )
    return api, registry


class _DenyingBackend(BackendProtocol):
    """Fails every operation: what the sandbox backend does with /artifact writes."""

    def ls(self, path):
        return type("LsResult", (), {"error": "denied", "entries": None})()

    def read(self, file_path, offset=0, limit=2000):
        raise AssertionError(f"read reached the sandbox backend: {file_path}")

    def write(self, file_path, content):
        raise AssertionError(f"write reached the sandbox backend: {file_path}")

    def edit(self, file_path, old_string, new_string, replace_all=False):
        raise AssertionError(f"edit reached the sandbox backend: {file_path}")

    def delete(self, file_path):
        raise AssertionError(f"delete reached the sandbox backend: {file_path}")


async def test_routes_installed_under_local_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "seatbelt")
    monkeypatch.setenv("DEEPAGENTS_HOME", str(tmp_path))
    api, registry = _make_api(tmp_path)
    await lss.extension(api)
    prefixes = sorted(route.name for route in registry.backend_routes)
    assert prefixes == ["/conversation_history/", "/large_tool_results/"]


async def test_routes_installed_for_bubblewrap(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "bubblewrap")
    monkeypatch.setenv("DEEPAGENTS_HOME", str(tmp_path))
    api, registry = _make_api(tmp_path)
    await lss.extension(api)
    assert sorted(route.name for route in registry.backend_routes) == [
        "/conversation_history/",
        "/large_tool_results/",
    ]


async def test_no_routes_without_local_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPAGENTS_HOME", str(tmp_path))
    api, registry = _make_api(tmp_path)
    await lss.extension(api)
    assert registry.backend_routes == []


async def test_no_routes_for_remote_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "modal")
    monkeypatch.setenv("DEEPAGENTS_HOME", str(tmp_path))
    api, registry = _make_api(tmp_path)
    await lss.extension(api)
    assert registry.backend_routes == []


def _composite_with_routes(tmp_path):
    routes = dict(lss._routes(tmp_path))
    return CompositeBackend(
        default=_DenyingBackend(),
        routes=routes,
    )


def test_archive_write_lands_in_profile_dir(tmp_path):
    import asyncio

    composite = _composite_with_routes(tmp_path)
    result = asyncio.run(
        composite.awrite("/conversation_history/session_abc.md", "# history")
    )
    assert result.error is None, result.error
    archive = tmp_path / "conversation_history" / "session_abc.md"
    assert archive.read_text() == "# history"


def test_large_tool_result_write_lands_in_profile_dir(tmp_path):
    import asyncio

    composite = _composite_with_routes(tmp_path)
    result = asyncio.run(
        composite.awrite("/large_tool_results/call_123", "big output")
    )
    assert result.error is None, result.error
    offloaded = tmp_path / "large_tool_results" / "call_123"
    assert offloaded.read_text() == "big output"


def test_media_write_lands_in_profile_dir(tmp_path):
    import asyncio

    composite = _composite_with_routes(tmp_path)
    result = asyncio.run(
        composite.awrite(
            "/conversation_history/media/abc123.png", "<image url=... />"
        )
    )
    assert result.error is None, result.error
    media = tmp_path / "conversation_history" / "media" / "abc123.png"
    assert media.exists()


def test_archive_read_round_trip(tmp_path):
    import asyncio

    composite = _composite_with_routes(tmp_path)
    archive = tmp_path / "conversation_history" / "session_abc.md"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text("prior content\n")
    responses = asyncio.run(
        composite.adownload_files(["/conversation_history/session_abc.md"])
    )
    assert responses[0].error is None
    assert responses[0].content == b"prior content\n"


def test_archive_delete_rolls_back(tmp_path):
    import asyncio

    composite = _composite_with_routes(tmp_path)
    archive = tmp_path / "conversation_history" / "session_abc.md"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text("to remove\n")
    result = asyncio.run(composite.adelete("/conversation_history/session_abc.md"))
    assert result.error is None, result.error
    assert not archive.exists()


def test_route_unit_is_not_a_raw_filesystem_backend(tmp_path):
    """dcode rejects bare FilesystemBackend routes in sandbox mode (hosting.py)."""
    for _prefix, unit in lss._routes(tmp_path):
        assert not isinstance(unit, FilesystemBackend)


def test_registered_routes_pass_hosting_validation(tmp_path):
    from deepagents_code.extensions.hosting import validate_backend_route
    from deepagents_code.extensions.registry import RegisteredUnit, SourceInfo

    for prefix, unit in lss._routes(tmp_path):
        item = RegisteredUnit(
            name=prefix,
            unit=unit,
            source=SourceInfo(path=tmp_path / "local_storage.py"),
        )
        validate_backend_route(
            item,
            protected_routes=set(),
            sandbox_active=True,
        )
