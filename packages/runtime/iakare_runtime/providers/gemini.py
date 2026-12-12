"""Google Gemini via the official SDK (google-genai 3.7.0). SDK retries disabled: the runtime owns retries."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any

import httpx2
from google import genai
from google.genai import errors, types

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, from_http_status
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Completion, ModelInfo, ToolCall
from iakare_runtime.tls import client_tls

NAME = "gemini"
MIN_SERVER_TIMEOUT_S = 10


class GeminiProvider:
    name = NAME

    def __init__(self, api_key: str, *, http_client: httpx2.AsyncClient | None = None) -> None:
        self._api_key = api_key
        self._http_client = http_client

    def __repr__(self) -> str:
        return "GeminiProvider(<key redacted>)"

    def _client(self, timeout_s: float) -> genai.Client:
        options = types.HttpOptions(
            timeout=max(1, int(timeout_s * 1000)),  # milliseconds (verified in SDK field description): the local timeout
            # The SDK also sends the timeout as X-Server-Timeout unless the header is set. The API rejects a deadline
            # under 10 s with 400 INVALID_ARGUMENT ("Minimum allowed deadline is 10s", seen live 2026-12-08), which
            # happened whenever little of the run's deadline was left; the local timeout still ends the call in time.
            headers={"X-Server-Timeout": str(max(MIN_SERVER_TIMEOUT_S, math.ceil(timeout_s)))},
            retry_options=types.HttpRetryOptions(attempts=1),
            httpx_async_client=self._http_client,
            # The shared TLS context (iakare_runtime.tls): the SDK otherwise loads the CA bundle for its HTTP client
            # and again for websockets (`ssl`) on every client, ~220 ms of CPU per call.
            client_args={"verify": client_tls()},
            async_client_args={"verify": client_tls(), "ssl": client_tls()},
        )
        return genai.Client(api_key=self._api_key, http_options=options)

    async def _call(self, coro: Any) -> Any:
        with self._errors():
            return await coro

    @contextmanager
    def _errors(self) -> Iterator[None]:
        try:
            yield
        except errors.APIError as exc:
            # The Gemini API answers 400 INVALID_ARGUMENT (reason API_KEY_INVALID) for a bad key, not 401.
            if exc.code == 400 and ("API_KEY_INVALID" in str(exc.details) or "API key not valid" in (exc.message or "")):
                raise RuntimeFailure(ErrorCode.unauthenticated, f"{NAME}: API key rejected") from None
            headers = getattr(getattr(exc, "response", None), "headers", None) or {}
            request_id = headers.get("x-request-id") if hasattr(headers, "get") else None
            raise from_http_status(
                int(exc.code), NAME, request_id, code=exc.status, message=exc.message, secrets=(self._api_key,)
            ) from None
        except httpx2.TimeoutException:
            raise RuntimeFailure(ErrorCode.timeout, f"{NAME}: request timed out") from None
        except httpx2.TransportError:
            raise RuntimeFailure(ErrorCode.unavailable, f"{NAME}: network error") from None

    @staticmethod
    def _contents(request: ChatRequest) -> tuple[list[types.Content], types.GenerateContentConfig]:
        contents = _gemini_contents(request.messages)
        tools = None
        if request.tools:
            tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)
                        for t in request.tools
                    ]
                )
            ]
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_output_tokens,
            temperature=request.temperature,
            tools=tools,
            # The runtime executes tools itself, after its policy checks: the SDK must never call anything.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True) if tools else None,
            response_mime_type="application/json" if request.json_output else None,
        )
        return contents, config

    async def generate_stream(self, request: ChatRequest) -> AsyncIterator[str | Completion]:
        contents, config = self._contents(request)
        client = self._client(request.timeout_s)
        parts: list[str] = []
        usage: Any = None
        response_id: str | None = None
        with self._errors():
            stream = await client.aio.models.generate_content_stream(model=request.model, contents=contents, config=config)
            async for chunk in stream:
                usage = chunk.usage_metadata or usage
                response_id = response_id or getattr(chunk, "response_id", None)
                text = chunk.text if isinstance(getattr(chunk, "text", None), str) else ""
                if text:
                    parts.append(text)
                    yield text
        if not parts:
            raise RuntimeFailure(ErrorCode.internal, f"{NAME}: response has no text (blocked or malformed)")
        yield Completion(
            text="".join(parts),
            model=request.model,
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=getattr(usage, "candidates_token_count", None),
            provider_request_id=response_id,
        )

    async def generate(self, request: ChatRequest) -> Completion:
        contents, config = self._contents(request)
        client = self._client(request.timeout_s)
        resp = await self._call(client.aio.models.generate_content(model=request.model, contents=contents, config=config))
        content = resp.candidates[0].content if resp.candidates and resp.candidates[0].content else None
        parts = list(content.parts or []) if content else []
        text = "".join(p.text for p in parts if isinstance(p.text, str) and not p.thought)
        calls = tuple(
            ToolCall(p.function_call.id or f"call_{i}", p.function_call.name or "", dict(p.function_call.args or {}))
            for i, p in enumerate(parts)
            if p.function_call is not None
        )
        if not text and not calls:
            raise RuntimeFailure(ErrorCode.internal, f"{NAME}: response has no text (blocked or malformed)")
        usage = resp.usage_metadata
        return Completion(
            text=text,
            model=request.model,
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=getattr(usage, "candidates_token_count", None),
            provider_request_id=getattr(resp, "response_id", None),
            tool_calls=calls,
            raw=content if calls else None,
        )

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        # One Content per input: some embedding models aggregate a plain list into a single vector (official docs).
        contents = [types.Content(parts=[types.Part(text=t)]) for t in texts]
        config = types.EmbedContentConfig(output_dimensionality=dimensions) if dimensions else None
        client = self._client(timeout_s)
        resp = await self._call(client.aio.models.embed_content(model=model, contents=contents, config=config))
        vectors = [list(e.values or []) for e in (resp.embeddings or [])]
        if len(vectors) != len(texts) or any(not v for v in vectors):
            raise RuntimeFailure(ErrorCode.internal, f"{NAME}: expected {len(texts)} embeddings, got {len(vectors)}")
        return vectors

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]:
        client = self._client(timeout_s)
        pager = await self._call(client.aio.models.list(config=types.ListModelsConfig(page_size=100)))
        out: list[ModelInfo] = []
        async for m in pager:
            actions = m.supported_actions or []
            purposes: list[Any] = []
            if "generateContent" in actions:
                purposes.append("generate")
            if "embedContent" in actions:
                purposes.append("embed")
            name = (m.name or "").removeprefix("models/")
            if name:
                out.append(ModelInfo(id=name, display_name=m.display_name, purposes=purposes or ["unknown"]))
        return out


def _gemini_contents(messages: list[ChatMessage]) -> list[types.Content]:
    """The model turn that asked for tools is echoed as returned (it may carry thought signatures); consecutive tool
    results become function_response parts of one user turn."""
    out: list[types.Content] = []
    for m in messages:
        if m.role == "tool":
            part = types.Part.from_function_response(
                name=m.tool_name or "", response={"error": m.content} if m.is_error else {"result": m.content}, id=m.tool_call_id
            )
            if out and out[-1].role == "user" and out[-1].parts and out[-1].parts[0].function_response is not None:
                out[-1].parts.append(part)
            else:
                out.append(types.Content(role="user", parts=[part]))
        elif m.role == "assistant" and m.tool_calls:
            if isinstance(m.raw, types.Content):
                out.append(m.raw)
            else:
                calls = [types.Part(function_call=types.FunctionCall(id=c.id, name=c.name, args=c.arguments or {})) for c in m.tool_calls]
                out.append(types.Content(role="model", parts=([types.Part(text=m.content)] if m.content else []) + calls))
        else:
            out.append(types.Content(role="model" if m.role == "assistant" else "user", parts=[types.Part(text=m.content)]))
    return out
