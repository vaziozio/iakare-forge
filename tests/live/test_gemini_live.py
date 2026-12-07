"""Live Gemini smoke test (opt-in, costs a few tokens). Never runs in CI by default.

IAKARE_LIVE_TESTS=1 IAKARE_LIVE_GEMINI_API_KEY=... IAKARE_LIVE_GEMINI_MODEL=... IAKARE_LIVE_GEMINI_EMBED_MODEL=... pytest -m live
Model IDs are not hard-coded: pick them from the model discovery endpoint for your key.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from iakare_runtime.providers.base import ChatMessage, ChatRequest
from iakare_runtime.providers.gemini import GeminiProvider

KEY = os.environ.get("IAKARE_LIVE_GEMINI_API_KEY")
MODEL = os.environ.get("IAKARE_LIVE_GEMINI_MODEL")
EMBED = os.environ.get("IAKARE_LIVE_GEMINI_EMBED_MODEL")
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("IAKARE_LIVE_TESTS") != "1" or not KEY, reason="live tests are opt-in"),
]


def test_gemini_list_generate_embed():
    provider = GeminiProvider(KEY or "")

    async def scenario() -> None:
        models = await provider.list_models(timeout_s=20)
        assert models and all(m.id for m in models)
        if MODEL:
            out = await provider.generate(
                ChatRequest(model=MODEL, system="Reply with one word.", messages=[ChatMessage("user", "Say ok")], max_output_tokens=20)
            )
            assert out.text.strip()
        if EMBED:
            vectors = await provider.embed(EMBED, ["alpha", "beta"], dimensions=None, timeout_s=20)
            assert len(vectors) == 2 and len(vectors[0]) == len(vectors[1]) > 0

    asyncio.run(scenario())
