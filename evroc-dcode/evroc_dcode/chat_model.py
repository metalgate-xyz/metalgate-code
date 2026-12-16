"""evroc-dcode chat model — a thin ``ChatOpenAI`` subclass.

dcode's ``class_path`` mechanism imports this class via
``importlib.import_module("evroc_dcode")`` and instantiates it with
``ChatModel(model=<model_name>, **kwargs)`` where ``kwargs`` includes
``base_url`` and ``api_key`` resolved from the ``[models.providers.evroc]``
config table.

Because the evroc endpoint is OpenAI-compatible, it inherits the Chat Completions behavior from `ChatOpenAI`, with evroc-specific defaults: `stream_usage=True` for dcode's token counter, and model profiles resolved from `data/_profiles.py` for the context limit.
"""

import os
from typing import Any

from langchain_core.language_models import ModelProfile
from langchain_openai import ChatOpenAI

_STREAM_USAGE = os.environ.get(
    "EVROC_STREAM_USAGE", ""
).strip().lower() not in {"0", "false", "no"}
"""Default for ``stream_usage``. Off only when EVROC_STREAM_USAGE is 0/false/no.

The endpoint streams a usage chunk only when ``stream_options`` is sent, and
dcode's token counter depends on the chunk reaching the message's ``usage_metadata``.
"""


class ChatModel(ChatOpenAI):
    """OpenAI-compatible chat model pointed at the evroc inference endpoint.

    Instantiated by dcode's ``class_path`` provider mechanism. All constructor
    kwargs (``model``, ``base_url``, ``api_key``, ``temperature``, ...) are
    forwarded by dcode from the ``[models.providers.evroc]`` config table and
    ``--model-params``. ``stream_usage`` defaults to ``True`` unless
    ``EVROC_STREAM_USAGE`` is set to 0/false/no.
    """

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("stream_usage", _STREAM_USAGE)
        super().__init__(**kwargs)

    def _resolve_model_profile(self) -> ModelProfile | None:
        from .data._profiles import _PROFILES

        profile = _PROFILES.get(self.model_name)
        if profile is None:
            return None
        return ModelProfile(profile)
