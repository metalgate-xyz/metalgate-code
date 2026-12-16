"""Dynamic model discovery for the evroc API.

The evroc-dcode package fetches model records from the evroc inference
endpoint and persists them to ``.evroc/models.json`` for dcode's ``/model``
switcher.

A record is a dict with an ``id`` plus any of the endpoint metadata dcode
consumes: ``capabilities`` (chat/vision/code/…) and ``max_model_len``.
``fetch_models`` and ``load_model_ids`` expose just the IDs; the full records
feed ``evroc_dcode.data._profiles`` so capability and context-size metadata
reaches dcode's model profiles.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://models.think.evroc.com/v1"

EVROC_DATA_DIR = Path(os.environ.get("EVROC_DATA_DIR", ".evroc"))
MODELS_FILE = EVROC_DATA_DIR / "models.json"


def fetch_model_records(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: float = 30,
) -> list[dict[str, Any]]:
    """Fetch model records (id, capabilities, max_model_len) from the evroc API.

    Fields absent from an entry are omitted from its record rather than
    defaulted, so a model the endpoint describes with only an ``id`` is
    persisted as ``{"id": ...}``.

    Returns an empty list on failure (missing key, network error); the cause
    is logged at WARNING level so a stale ``models.json`` launch is
    distinguishable from success.
    """
    api_key = api_key or os.environ.get("EVROC_API_KEY", "")
    if not api_key:
        logger.warning("EVROC_API_KEY is not set; cannot fetch models")
        return []

    base_url = base_url or os.environ.get("EVROC_BASE_URL", DEFAULT_BASE_URL)
    try:
        response = requests.get(
            f"{base_url}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        logger.warning("Failed to fetch evroc models: %s", e)
        return []

    records: list[dict[str, Any]] = []
    for entry in response.json().get("data", []):
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        record: dict[str, Any] = {"id": entry["id"]}
        if "capabilities" in entry:
            record["capabilities"] = entry["capabilities"]
        if "max_model_len" in entry:
            record["max_model_len"] = entry["max_model_len"]
        records.append(record)
    return records


def fetch_models(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: float = 30,
) -> list[str]:
    """Fetch available model IDs from the evroc API.

    Returns an empty list on failure (missing key, network error); the cause
    is logged at WARNING level so a stale ``models.json`` launch is
    distinguishable from success.
    """
    return [
        record["id"]
        for record in fetch_model_records(
            api_key=api_key, base_url=base_url, timeout=timeout
        )
    ]


def save_models(
    models: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Fetch (if needed) and persist models to ``.evroc/models.json``.

    Accepts full records (dicts with an ``id`` plus optional
    ``capabilities`` / ``max_model_len``).

    Returns the IDs written; empty list if nothing was saved.
    """
    if models is None:
        models = fetch_model_records()
    if not models:
        return []

    ids = [record["id"] for record in models]

    EVROC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_FILE.write_text(json.dumps(models), encoding="utf-8")
    logger.info("Saved %d evroc models to %s", len(models), MODELS_FILE)
    return ids


def load_model_ids() -> list[str]:
    """Load model IDs from ``.evroc/models.json`` (empty list if absent)."""
    if not MODELS_FILE.exists():
        return []
    return [
        entry["id"]
        for entry in json.loads(MODELS_FILE.read_text(encoding="utf-8"))
    ]
