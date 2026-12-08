"""Tests for the seatbelt sandbox awareness extension.

Structural only: the extension registers its middleware exactly under the
seatbelt sandbox and not otherwise, and the middleware injects the guidance
block on every model call. The guidance text itself is prose and is not
asserted by tests.
"""

from __future__ import annotations

import pytest
import seatbelt_sandbox_awareness as sa
from deepagents_code.extensions.api import ExtensionAPI, ExtensionMode
from deepagents_code.extensions.discovery import SourceInfo
from deepagents_code.extensions.registry import ExtensionRegistry, SourceScope
from langchain_core.messages import SystemMessage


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
            path=tmp_path / "seatbelt_awareness.py",
            is_package=False,
            source_id="seatbelt_sandbox_awareness@test",
            scope=SourceScope.TEMPORARY,
            version="0.1.0",
        ),
        cwd=tmp_path,
        mode=ExtensionMode.HEADLESS,
    )
    return api, registry


class _RecordingHandler:
    def __init__(self):
        self.request = None

    def __call__(self, request):
        self.request = request
        return "model-response"


class _AsyncRecordingHandler:
    def __init__(self):
        self.request = None

    async def __call__(self, request):
        self.request = request
        return "model-response"


class _FakeRequest:
    """Minimal stand-in for langchain's ModelRequest."""

    def __init__(self, system_message=None):
        self.system_message = system_message

    def override(self, **kw):
        new = object.__new__(type(self))
        new.__dict__.update(self.__dict__)
        new.__dict__.update(kw)
        return new


async def test_guidance_installed_when_seatbelt_sandbox_active(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "seatbelt")
    api, registry = _make_api(tmp_path)
    await sa.extension(api)
    names = [registered.name for registered in registry.middleware]
    assert names == ["seatbelt_sandbox_guidance"]


async def test_guidance_skipped_for_other_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPAGENTS_CODE_SERVER_SANDBOX_TYPE", "bubblewrap")
    api, registry = _make_api(tmp_path)
    await sa.extension(api)
    assert registry.middleware == []


async def test_guidance_skipped_without_sandbox(tmp_path):
    api, registry = _make_api(tmp_path)
    await sa.extension(api)
    assert registry.middleware == []


def test_guidance_appended_after_existing_system_prompt():
    request = _FakeRequest(
        system_message=SystemMessage(content=[{"type": "text", "text": "base"}])
    )
    handler = _RecordingHandler()
    mw = sa.SeatbeltGuidanceMiddleware()
    result = mw.wrap_model_call(request, handler)
    assert result == "model-response"
    blocks = handler.request.system_message.content_blocks
    assert blocks[0]["text"] == "base"
    assert blocks[1]["text"] == sa.GUIDANCE


def test_guidance_added_when_system_prompt_is_missing():
    request = _FakeRequest(system_message=None)
    handler = _RecordingHandler()
    mw = sa.SeatbeltGuidanceMiddleware()
    mw.wrap_model_call(request, handler)
    first = handler.request.system_message.content_blocks[0]
    assert first["text"] == sa.GUIDANCE


async def test_guidance_injected_on_async_model_call():
    request = _FakeRequest(
        system_message=SystemMessage(content=[{"type": "text", "text": "base"}])
    )
    handler = _AsyncRecordingHandler()
    mw = sa.SeatbeltGuidanceMiddleware()
    result = await mw.awrap_model_call(request, handler)
    assert result == "model-response"
    blocks = handler.request.system_message.content_blocks
    assert blocks[0]["text"] == "base"
    assert blocks[1]["text"] == sa.GUIDANCE


def test_guidance_not_empty():
    assert sa.GUIDANCE.strip()
