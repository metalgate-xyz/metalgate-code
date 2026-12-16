"""Fetch evroc models and write .evroc/models.json for the dcode /model switcher.

Run by ``run.sh`` before launching dcode. A failed fetch logs a warning and
exits 0 so dcode can still launch against a stale ``models.json`` rather than
aborting the whole session.
"""

from __future__ import annotations

import logging

from evroc_dcode import fetch_model_records, save_models

logging.basicConfig(level=logging.INFO, format="%(message)s")

ids = save_models(fetch_model_records())
print(f"Fetched {len(ids)} models")
