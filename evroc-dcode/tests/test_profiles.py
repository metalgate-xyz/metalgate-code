"""Tests for dynamic model profiles in evroc_dcode.data._profiles."""

import importlib.util
import json
from pathlib import Path
from typing import Any

_PROFILES_FILE = (
    Path(__file__).resolve().parents[1] / "evroc_dcode" / "data" / "_profiles.py"
)


def _load_profiles_module() -> Any:
    """Execute _profiles.py the way dcode's discovery loader does."""
    spec = importlib.util.spec_from_file_location(
        "evroc_dcode.data._profiles", _PROFILES_FILE
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_profiles_load_models_json_from_data_dir(tmp_path, monkeypatch):
    """The profiles load from EVROC_DATA_DIR, not the cwd."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "models.json").write_text(
        json.dumps([{"id": "org/model-a"}, {"id": "org/model-b"}]),
        encoding="utf-8",
    )
    cwd = tmp_path / "cwd"
    (cwd / ".evroc").mkdir(parents=True)
    (cwd / ".evroc" / "models.json").write_text(
        json.dumps([{"id": "cwd/model"}]), encoding="utf-8"
    )
    monkeypatch.setenv("EVROC_DATA_DIR", str(data_dir))
    monkeypatch.chdir(cwd)

    module = _load_profiles_module()

    assert module._PROFILES == {
        "org/model-a": {
            "name": "org/model-a",
            "tool_calling": True,
            "text_inputs": True,
            "text_outputs": True,
        },
        "org/model-b": {
            "name": "org/model-b",
            "tool_calling": True,
            "text_inputs": True,
            "text_outputs": True,
        },
    }


def test_profiles_empty_without_model_file(tmp_path, monkeypatch):
    """No model file means no profiles, not an error."""
    monkeypatch.setenv("EVROC_DATA_DIR", str(tmp_path))

    module = _load_profiles_module()

    assert module._PROFILES == {}


def test_chat_capability_filtering(tmp_path, monkeypatch):
    """Non-chat models drop; a record with no capabilities is kept."""
    (tmp_path / "models.json").write_text(
        json.dumps(
            [
                {"id": "chat/model", "capabilities": ["chat"]},
                {"id": "embed/model", "capabilities": ["embedding"]},
                {"id": "bare/model"},
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVROC_DATA_DIR", str(tmp_path))

    module = _load_profiles_module()

    assert set(module._PROFILES) == {"chat/model", "bare/model"}


def test_vision_and_context_metadata(tmp_path, monkeypatch):
    """Vision and max_model_len map to image_inputs and max_input_tokens."""
    (tmp_path / "models.json").write_text(
        json.dumps(
            [
                {
                    "id": "vision/model",
                    "capabilities": ["chat", "vision"],
                    "max_model_len": 262144,
                },
                {"id": "plain/model", "capabilities": ["chat"]},
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVROC_DATA_DIR", str(tmp_path))

    module = _load_profiles_module()

    assert module._PROFILES["vision/model"]["image_inputs"] is True
    assert module._PROFILES["vision/model"]["image_url_inputs"] is True
    assert module._PROFILES["vision/model"]["max_input_tokens"] == 262144
    assert "image_inputs" not in module._PROFILES["plain/model"]
    assert "image_url_inputs" not in module._PROFILES["plain/model"]
    assert "max_input_tokens" not in module._PROFILES["plain/model"]
