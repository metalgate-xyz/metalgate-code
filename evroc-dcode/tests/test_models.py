"""Tests for models.json persistence in evroc_dcode.models."""

import json

import evroc_dcode.models as models


def test_save_and_load_round_trip(tmp_path, monkeypatch):
    """Records round-trip through the file."""
    monkeypatch.setattr(models, "EVROC_DATA_DIR", tmp_path)
    monkeypatch.setattr(models, "MODELS_FILE", tmp_path / "models.json")

    saved = models.save_models(
        [
            {"id": "a/model", "capabilities": ["chat"], "max_model_len": 262144},
            {"id": "b/model"},
        ]
    )
    assert saved == ["a/model", "b/model"]

    on_disk = json.loads((tmp_path / "models.json").read_text(encoding="utf-8"))
    assert on_disk == [
        {"id": "a/model", "capabilities": ["chat"], "max_model_len": 262144},
        {"id": "b/model"},
    ]
    assert models.load_model_ids() == ["a/model", "b/model"]
