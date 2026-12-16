"""Model profiles for the evroc-dcode provider.

Reads ``models.json`` from ``EVROC_DATA_DIR`` at import time and builds
``_PROFILES`` dynamically.  ``run.sh`` fetches model records from the evroc
API, writes ``models.json`` into the data dir, and exports ``EVROC_DATA_DIR``
before launching dcode.

The path must be independent of the process cwd: to decouple the lookup
from the dcode discovering process.

Each entry is a record with an ``id`` plus optional ``capabilities``
and ``max_model_len`` (as fetched from the API).  Only chat-capable models
become profiles: without a ``"chat"`` capability the model cannot serve
agent traffic, and listing an embedding or transcription model in the
switcher would only produce a
dead entry.  A record with no ``capabilities`` at all is kept — the API
does not guarantee the field — while a record whose capabilities exclude
``"chat"`` is dropped.
"""

import json
import os
from pathlib import Path

from langchain_core.language_models import ModelProfile

_PROFILES: dict[str, ModelProfile] = {}

_data_dir = Path(os.environ.get("EVROC_DATA_DIR", ".evroc"))
_models_file = _data_dir / "models.json"
if _models_file.is_file():
    for _entry in json.loads(_models_file.read_text(encoding="utf-8")):
        _id = _entry["id"]
        _capabilities = _entry.get("capabilities")
        _max_model_len = _entry.get("max_model_len")
        if _capabilities is not None and "chat" not in _capabilities:
            continue
        _PROFILES[_id] = {
            "name": _id,
            "tool_calling": True,
            "text_inputs": True,
            "text_outputs": True,
        }
        if _capabilities is not None and "vision" in _capabilities:
            _PROFILES[_id]["image_inputs"] = True
            _PROFILES[_id]["image_url_inputs"] = True
        if _max_model_len is not None:
            _PROFILES[_id]["max_input_tokens"] = _max_model_len
