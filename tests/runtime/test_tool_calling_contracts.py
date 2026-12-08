"""Contract tests for tool calling (M3): request and response shapes per provider, against FIXTURE responses.

Shapes follow the official references read on 2026-12-07 (ADR-0012): OpenAI Chat Completions `tools`/`tool_calls`,
Anthropic Messages `tools`/`tool_use`/`tool_result`, Gemini `function_declarations` through the google-genai SDK.
"""

from __future__ import annotations

import httpx
import httpx2

from iakare_runtime.providers.base import ChatMessage, ChatRequest, ToolCall, ToolDef
from iakare_runtime.providers.gemini import GeminiProvider
from iakare_runtime.providers.http_providers import AnthropicProvider, OpenAIProvider
from tests.runtime.test_provider_contracts import Recorder, run

TOOL = ToolDef(
    "get_order_status",
    "Order status by ID",
    {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
)
CALL = ToolCall("call_1", "get_order_status", {"order_id": "A1001"})
FIRST = ChatRequest(model="m-1", system="sys", messages=[ChatMessage("user", "Where is A1001?")], timeout_s=5, tools=(TOOL,))


def _second(raw: object = None) -> ChatRequest:
    return ChatRequest(
        model="m-1",
        system="sys",
        messages=[
            ChatMessage("user", "Where is A1001?"),
            ChatMessage("assistant", "", tool_calls=(CALL,), raw=raw),
            ChatMessage("tool", '{"status": "shipped"}', tool_call_id="call_1", tool_name="get_order_status"),
        ],
        timeout_s=5,
        tools=(TOOL,),
    )


# ---------------------------------------------------------------- OpenAI / compatible


def test_openai_tools_request_and_tool_calls_response():
    rec = Recorder(
        body={
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "get_order_status", "arguments": '{"order_id":"A1001"}'},
                            },
                            {"id": "call_2", "type": "function", "function": {"name": "get_order_status", "arguments": "{not json"}},
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 9},
        }
    )
    provider = OpenAIProvider("https://api.example.test/v1", None, compatible=True, transport=httpx.MockTransport(rec))
    out = run(provider.generate(FIRST))
    sent = rec.sent()
    assert sent["tools"] == [
        {"type": "function", "function": {"name": TOOL.name, "description": TOOL.description, "parameters": TOOL.parameters}}
    ]
    assert "tool_choice" not in sent  # default "auto"; Ollama does not accept the field
    assert out.text == "" and out.tool_calls == (CALL, ToolCall("call_2", "get_order_status", None))  # invalid JSON → None


def test_openai_tool_result_turns():
    rec = Recorder(body={"choices": [{"message": {"role": "assistant", "content": "Shipped."}}], "usage": {}})
    provider = OpenAIProvider("https://api.example.test/v1", "sk-fixture", compatible=False, transport=httpx.MockTransport(rec))
    out = run(provider.generate(_second()))
    msgs = rec.sent()["messages"]
    assert msgs[2] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "get_order_status", "arguments": '{"order_id": "A1001"}'}}
        ],
    }
    assert msgs[3] == {"role": "tool", "tool_call_id": "call_1", "content": '{"status": "shipped"}'}
    assert out.text == "Shipped." and out.tool_calls == ()


# ---------------------------------------------------------------- Anthropic


def test_anthropic_tool_use_and_tool_result():
    blocks = [
        {"type": "text", "text": "Let me check."},
        {"type": "tool_use", "id": "call_1", "name": "get_order_status", "input": {"order_id": "A1001"}},
    ]
    rec = Recorder(body={"content": blocks, "stop_reason": "tool_use", "usage": {"input_tokens": 30, "output_tokens": 12}})
    provider = AnthropicProvider("ak-fixture", transport=httpx.MockTransport(rec))
    out = run(provider.generate(FIRST))
    assert rec.sent()["tools"] == [{"name": TOOL.name, "description": TOOL.description, "input_schema": TOOL.parameters}]
    assert out.text == "Let me check." and out.tool_calls == (CALL,) and out.raw == blocks

    rec2 = Recorder(body={"content": [{"type": "text", "text": "Shipped."}], "stop_reason": "end_turn", "usage": {}})
    provider2 = AnthropicProvider("ak-fixture", transport=httpx.MockTransport(rec2))
    run(provider2.generate(_second(raw=blocks)))
    msgs = rec2.sent()["messages"]
    assert msgs[1] == {"role": "assistant", "content": blocks}  # echoed verbatim
    assert msgs[2] == {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": '{"status": "shipped"}', "is_error": False}],
    }


# ---------------------------------------------------------------- Gemini (SDK over a mock httpx2 transport)


def test_gemini_function_calling_contract():
    rec = Recorder(
        body={
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {"functionCall": {"name": "get_order_status", "args": {"order_id": "A1001"}}, "thoughtSignature": "c2ln"}
                        ],
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 8},
        }
    )
    provider = GeminiProvider("gm-fixture", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(rec)))
    out = run(provider.generate(FIRST))
    sent = rec.sent()
    decl = sent["tools"][0]["functionDeclarations"][0]
    # The SDK serialises this field in snake case on the wire (google-genai 3.7.0); we assert what it sends.
    assert decl["name"] == "get_order_status" and decl["parameters_json_schema"] == TOOL.parameters
    assert (
        len(out.tool_calls) == 1 and out.tool_calls[0].name == "get_order_status" and out.tool_calls[0].arguments == {"order_id": "A1001"}
    )
    assert out.raw is not None  # the model turn is kept to echo its thought signature

    rec2 = Recorder(body={"candidates": [{"content": {"role": "model", "parts": [{"text": "Shipped."}]}}], "usageMetadata": {}})
    provider2 = GeminiProvider("gm-fixture", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(rec2)))
    call = out.tool_calls[0]
    second = ChatRequest(
        model="m-1",
        system="sys",
        messages=[
            ChatMessage("user", "Where is A1001?"),
            ChatMessage("assistant", "", tool_calls=out.tool_calls, raw=out.raw),
            ChatMessage("tool", '{"status": "shipped"}', tool_call_id=call.id, tool_name=call.name),
        ],
        timeout_s=5,
        tools=(TOOL,),
    )
    assert run(provider2.generate(second)).text == "Shipped."
    contents = rec2.sent()["contents"]
    assert contents[1]["role"] == "model" and contents[1]["parts"][0]["thoughtSignature"] == "c2ln"
    assert contents[2]["role"] == "user"
    assert contents[2]["parts"][0]["functionResponse"]["name"] == "get_order_status"
    assert contents[2]["parts"][0]["functionResponse"]["response"] == {"result": '{"status": "shipped"}'}


# ---------------------------------------------------------------- JSON mode (wizard planner, ADR-0014)


def test_json_mode_request_shapes():
    plain = ChatRequest(model="m-1", system="Reply in JSON", messages=[ChatMessage("user", "x")], timeout_s=5)
    asked = ChatRequest(model="m-1", system="Reply in JSON", messages=[ChatMessage("user", "x")], timeout_s=5, json_output=True)

    rec = Recorder(body={"choices": [{"message": {"role": "assistant", "content": "{}"}}], "usage": {}})
    provider = OpenAIProvider("https://api.example.test/v1", None, compatible=True, transport=httpx.MockTransport(rec))
    run(provider.generate(plain))
    assert "response_format" not in rec.sent()
    run(provider.generate(asked))
    assert rec.sent()["response_format"] == {"type": "json_object"}

    grec = Recorder(body={"candidates": [{"content": {"role": "model", "parts": [{"text": "{}"}]}}], "usageMetadata": {}})
    gemini = GeminiProvider("gm-fixture", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(grec)))
    run(gemini.generate(asked))
    assert grec.sent()["generationConfig"]["responseMimeType"] == "application/json"
