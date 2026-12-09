"""One small interface over LLM providers, using plain HTTP (no vendor SDKs).

    llm = get_llm()
    resp = llm.complete(system, [Msg("user", "...")], tools=[...], json_mode=True)

Backends: Anthropic Messages API, and any OpenAI-compatible Chat Completions API (OpenAI,
Groq, a local Ollama). Provider "heuristic" returns None from get_llm(): callers then use
their rule-based path, so the app and CI work with no key and no network.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from app.core.config import get_settings


class LLMError(Exception):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Msg:
    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)  # assistant asking for tools
    tool_call_id: str | None = None  # tool result


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int


class LLM(Protocol):
    provider: str
    model: str

    def complete(
        self,
        system: str,
        messages: list[Msg],
        *,
        tools: list[Tool] | None = None,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> LLMResponse: ...


# Tests replace this with a client bound to a fake server.
_http_factory: Callable[[str, float], httpx.Client] | None = None


def set_http_factory(factory: Callable[[str, float], httpx.Client] | None) -> None:
    global _http_factory
    _http_factory = factory


def _http(base_url: str, timeout: float) -> httpx.Client:
    if _http_factory is not None:
        return _http_factory(base_url, timeout)
    return httpx.Client(base_url=base_url, timeout=timeout)


def _post(
    base: str, path: str, headers: dict[str, str], body: dict[str, Any], timeout: float
) -> dict[str, Any]:
    try:
        with _http(base, timeout) as c:
            r = c.post(path, headers=headers, json=body)
    except httpx.HTTPError as e:
        raise LLMError(f"Couldn't reach the model API: {e.__class__.__name__}") from None
    if r.status_code != 200:
        raise LLMError(f"Model API error {r.status_code}: {r.text[:300]}")
    data: dict[str, Any] = r.json()
    return data


class AnthropicLLM:
    provider = "anthropic"

    def __init__(self, model: str, api_key: str, timeout: float) -> None:
        self.model, self.api_key, self.timeout = model, api_key, timeout

    def _messages(self, messages: list[Msg]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "tool":
                block = {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content}
                # Consecutive tool results go into one user turn.
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
            elif m.role == "assistant" and m.tool_calls:
                blocks: list[dict[str, Any]] = (
                    [{"type": "text", "text": m.content}] if m.content else []
                )
                blocks += [
                    {"type": "tool_use", "id": t.id, "name": t.name, "input": t.arguments}
                    for t in m.tool_calls
                ]
                out.append({"role": "assistant", "content": blocks})
            else:
                out.append({"role": m.role, "content": m.content})
        return out

    def complete(
        self,
        system: str,
        messages: list[Msg],
        *,
        tools: list[Tool] | None = None,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system
            + ("\nRespond with a single JSON object and nothing else." if json_mode else ""),
            "messages": self._messages(messages),
        }
        if tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in tools
            ]
        started = time.monotonic()
        data = _post(
            "https://api.anthropic.com",
            "/v1/messages",
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            body,
            self.timeout,
        )
        text = "".join(
            b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"
        )
        calls = [
            ToolCall(b["id"], b["name"], b.get("input") or {})
            for b in data.get("content", [])
            if b.get("type") == "tool_use"
        ]
        usage = data.get("usage") or {}
        return LLMResponse(
            text,
            calls,
            usage.get("input_tokens"),
            usage.get("output_tokens"),
            int((time.monotonic() - started) * 1000),
        )


class OpenAICompatLLM:
    provider = "openai"

    def __init__(self, model: str, api_key: str, base_url: str, timeout: float) -> None:
        self.model, self.api_key, self.timeout = model, api_key, timeout
        self.base_url = base_url.rstrip("/") or "https://api.openai.com/v1"

    def complete(
        self,
        system: str,
        messages: list[Msg],
        *,
        tools: list[Tool] | None = None,
        json_mode: bool = False,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m.role == "tool":
                msgs.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
            elif m.role == "assistant" and m.tool_calls:
                msgs.append(
                    {
                        "role": "assistant",
                        "content": m.content or None,
                        "tool_calls": [
                            {
                                "id": t.id,
                                "type": "function",
                                "function": {"name": t.name, "arguments": json.dumps(t.arguments)},
                            }
                            for t in m.tool_calls
                        ],
                    }
                )
            else:
                msgs.append({"role": m.role, "content": m.content})
        body: dict[str, Any] = {
            "model": self.model,
            "messages": msgs,
            "max_tokens": max_tokens,
            "temperature": 0,
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        started = time.monotonic()
        # httpx joins base_url paths: ".../v1" + "/chat/completions" -> ".../v1/chat/completions"
        data = _post(self.base_url, "/chat/completions", headers, body, self.timeout)
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        calls: list[ToolCall] = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(c.get("id", ""), c["function"]["name"], args))
        usage = data.get("usage") or {}
        return LLMResponse(
            msg.get("content") or "",
            calls,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            int((time.monotonic() - started) * 1000),
        )


def get_llm() -> LLM | None:
    s = get_settings()
    provider = s.llm_provider.lower()
    if provider == "heuristic":
        return None
    if provider == "anthropic":
        if not s.llm_api_key:
            raise LLMError("LLM_PROVIDER=anthropic needs LLM_API_KEY")
        return AnthropicLLM(s.llm_model or "claude-haiku-5-5", s.llm_api_key, s.llm_timeout_seconds)
    if provider == "openai":
        if not s.llm_model:
            raise LLMError("LLM_PROVIDER=openai needs LLM_MODEL")
        return OpenAICompatLLM(s.llm_model, s.llm_api_key, s.llm_base_url, s.llm_timeout_seconds)
    raise LLMError(f"Unknown LLM_PROVIDER {s.llm_provider!r}")


def describe() -> tuple[str, str]:
    s = get_settings()
    if s.llm_provider.lower() == "heuristic":
        return "heuristic", "rules-v1"
    return s.llm_provider.lower(), s.llm_model or (
        "claude-haiku-5-5" if s.llm_provider == "anthropic" else ""
    )


def parse_json(text: str) -> dict[str, Any]:
    """Models sometimes wrap JSON in prose or code fences: take the outermost object."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise LLMError("The model didn't return JSON")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"The model returned invalid JSON: {e.msg}") from None
    if not isinstance(data, dict):
        raise LLMError("The model returned JSON that isn't an object")
    return data
