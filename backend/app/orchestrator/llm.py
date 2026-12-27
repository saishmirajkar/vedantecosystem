"""LLM providers behind one small interface.

* `AnthropicProvider` — Claude through the Messages API (manual tool loop driven by `agents.base_agent`).
* `OfflineProvider` — no model: agents answer with deterministic keyword rules over READ tools. Lets the platform run
  and be demoed without an API key.
* `ScriptedProvider` — tests queue exact model turns (text and tool calls) to exercise the real loop.

Content blocks are passed back to the API unchanged within a turn (thinking blocks included), so the provider returns
the SDK's own block objects; `block_get` reads them and plain dicts alike.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings, get_settings

log = logging.getLogger("above.ai")

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def block_get(block: Any, key: str, default: Any = None) -> Any:
    if isinstance(block, dict):
        return block.get(key, default)
    return getattr(block, key, default)


@dataclass
class LLMResponse:
    content: list[Any]
    stop_reason: str | None
    usage: dict[str, int] = field(default_factory=dict)
    model: str | None = None
    stop_details: Any = None

    @property
    def text(self) -> str:
        return "\n".join(block_get(b, "text", "") for b in self.content if block_get(b, "type") == "text").strip()

    @property
    def tool_uses(self) -> list[Any]:
        return [b for b in self.content if block_get(b, "type") == "tool_use"]


class LLMProvider:
    name = "base"
    model: str | None = None
    is_llm = True

    def complete(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int, effort: str) -> LLMResponse:
        raise NotImplementedError

    def structured(self, *, system: str, messages: list[dict[str, Any]], schema: dict[str, Any], max_tokens: int,
                   effort: str) -> dict[str, Any] | None:
        """One JSON object matching `schema`, or None if unavailable (callers fall back to rules)."""
        return None


class OfflineProvider(LLMProvider):
    name = "offline"
    model = None
    is_llm = False


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, settings: Settings):
        import anthropic

        self.model = settings.ai_model
        self.fallbacks = settings.ai_server_fallbacks
        self.client = anthropic.Anthropic(api_key=settings.anthropic_api_key,
                                          timeout=float(settings.ai_agent_timeout_seconds), max_retries=2)

    def _create(self, **kwargs: Any) -> Any:
        kwargs["model"] = self.model
        kwargs["thinking"] = {"type": "adaptive"}
        if self.fallbacks:
            return self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
        return self.client.messages.create(**kwargs)

    @staticmethod
    def _usage(resp: Any) -> dict[str, int]:
        u = getattr(resp, "usage", None)
        if u is None:
            return {}
        return {k: int(getattr(u, k, 0) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                         "cache_creation_input_tokens")}

    def complete(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int, effort: str) -> LLMResponse:
        kwargs: dict[str, Any] = {"system": system, "messages": messages, "max_tokens": max_tokens,
                                  "output_config": {"effort": effort}}
        if tools:
            kwargs["tools"] = tools
        resp = self._create(**kwargs)
        return LLMResponse(content=list(resp.content), stop_reason=resp.stop_reason, usage=self._usage(resp),
                           model=getattr(resp, "model", self.model), stop_details=getattr(resp, "stop_details", None))

    def structured(self, *, system: str, messages: list[dict[str, Any]], schema: dict[str, Any], max_tokens: int,
                   effort: str) -> dict[str, Any] | None:
        resp = self._create(system=system, messages=messages, max_tokens=max_tokens,
                            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        if resp.stop_reason != "end_turn":
            return None
        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")
        return json.loads(text) if text else None


class ScriptedProvider(LLMProvider):
    """Deterministic provider for tests. Queue turns with `add_turn` (and routing results with `add_route`); every
    call is recorded in `calls` for assertions."""

    name = "scripted"
    model = "scripted-model"

    def __init__(self) -> None:
        self.turns: deque[LLMResponse] = deque()
        self.routes: deque[dict[str, Any] | None] = deque()
        self.calls: list[dict[str, Any]] = []

    def add_text(self, text: str) -> ScriptedProvider:
        self.turns.append(LLMResponse(content=[{"type": "text", "text": text}], stop_reason="end_turn"))
        return self

    def add_tool_call(self, name: str, tool_input: dict[str, Any], *, tool_id: str | None = None,
                      text: str | None = None) -> ScriptedProvider:
        blocks: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
        blocks.append({"type": "tool_use", "id": tool_id or f"toolu_{len(self.turns)}_{name}", "name": name,
                       "input": tool_input})
        self.turns.append(LLMResponse(content=blocks, stop_reason="tool_use"))
        return self

    def add_refusal(self) -> ScriptedProvider:
        self.turns.append(LLMResponse(content=[], stop_reason="refusal"))
        return self

    def add_structured(self, obj: dict[str, Any] | None) -> ScriptedProvider:
        """Queue the next structured answer (decision judgements use the same queue as routing)."""
        self.routes.append(obj)
        return self

    def add_route(self, agents: list[str], clarifying_question: str | None = None) -> ScriptedProvider:
        self.routes.append({"agents": agents, "clarifying_question": clarifying_question})
        return self

    def complete(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 max_tokens: int, effort: str) -> LLMResponse:
        self.calls.append({"kind": "complete", "system": system, "messages": json.loads(json.dumps(
            messages, default=str)), "tools": [t["name"] for t in tools]})
        if not self.turns:
            return LLMResponse(content=[{"type": "text", "text": "(no scripted turn)"}], stop_reason="end_turn")
        return self.turns.popleft()

    def structured(self, *, system: str, messages: list[dict[str, Any]], schema: dict[str, Any], max_tokens: int,
                   effort: str) -> dict[str, Any] | None:
        self.calls.append({"kind": "structured", "system": system, "messages": messages})
        return self.routes.popleft() if self.routes else None


_override: LLMProvider | None = None


def set_provider_override(provider: LLMProvider | None) -> None:
    """Tests only: force a provider for subsequent requests."""
    global _override
    _override = provider


def get_provider() -> LLMProvider:
    if _override is not None:
        return _override
    settings = get_settings()
    if settings.effective_ai_provider == "anthropic" and settings.anthropic_api_key:
        return AnthropicProvider(settings)
    return OfflineProvider()
