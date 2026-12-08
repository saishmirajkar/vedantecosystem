"""Consolidates agent results into one reply: text, typed cards (each with a label) and an overall status."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.base_agent import AgentResult


@dataclass
class Reply:
    text: str
    cards: list[dict[str, Any]] = field(default_factory=list)
    status: str = "ok"  # ok | partial | error | clarify
    agents: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


def build(results: list[AgentResult], *, offline: bool) -> Reply:
    usage: dict[str, int] = {}
    cards: list[dict[str, Any]] = []
    for r in results:
        for k, v in r.usage.items():
            usage[k] = usage.get(k, 0) + v
        cards.extend({**c, "agent": r.agent_key} for c in r.cards)
    failed = [r for r in results if r.status == "error"]
    if len(results) == 1:
        text = results[0].text
    else:
        text = "\n\n".join(f"**{r.name}**\n{r.text}" for r in results)
    status = "ok"
    if failed and len(failed) == len(results):
        status = "error"
    elif failed or any(r.status == "partial" for r in results):
        status = "partial"
    if offline:
        text += "\n\n_Offline assistant: answers come from fixed rules over your records._"
    return Reply(text=text.strip(), cards=cards, status=status, agents=[r.agent_key for r in results], usage=usage)
