"""Local mode: a self-hosted, OpenAI-compatible model server configured for this installation (BACKLOG M25-2).

Nothing here is a catalog: availability comes from probing the server, and the wizard only fills the endpoint and
model names the operator configured (IAKARE_LOCAL_*, see planner.wizard.LocalEndpoint), never guessed ones.
"""

from __future__ import annotations

from typing import Any

from iakare_api.config import Settings
from iakare_api.runtime.deps import RuntimeDeps
from iakare_runtime.errors import RuntimeFailure


def _no_secrets(ref: str) -> str:  # local mode needs no credential; any lookup is a bug
    raise RuntimeError("local mode never resolves secrets")


async def local_info(settings: Settings, deps: RuntimeDeps) -> dict[str, Any]:
    if not settings.local_model_url:
        return {"configured": False}
    out: dict[str, Any] = {
        "configured": True,
        "chatModel": settings.local_chat_model,
        "embedModel": settings.local_embed_model,
        "reachable": False,
        "missing": [],
        "error": None,
    }
    try:
        provider = deps.provider_factory("openai-compatible", {"baseUrl": settings.local_model_url}, {}, _no_secrets)
        available = {m.id for m in await provider.list_models(timeout_s=3)}
    except RuntimeFailure as exc:
        out["error"] = exc.code.value
        return out
    out["reachable"] = True
    out["missing"] = [m for m in (settings.local_chat_model, settings.local_embed_model) if not _present(m, available)]
    return out


def _present(model: str, available: set[str]) -> bool:
    # Ollama reports "name:tag"; a bare name means ":latest".
    return model in available or (":" not in model and f"{model}:latest" in available)
