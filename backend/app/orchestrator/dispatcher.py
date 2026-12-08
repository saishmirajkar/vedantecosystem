"""Dispatcher: runs the selected agents one after another, each in its own savepoint, with failures isolated."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.agents.base_agent import AgentResult, BaseAgent
from app.ai_tools.base import ToolContext
from app.core.scope import AccessContext
from app.orchestrator.llm import LLMProvider
from app.orchestrator.models import AgentExecutionLog

log = logging.getLogger("above.ai")


def dispatch(db: Session, ctx: AccessContext, agents: list[BaseAgent], message: str, *,
             history: list[dict[str, Any]], conversation_id: uuid.UUID, unit_id: uuid.UUID | None,
             project_id: uuid.UUID | None, provider: LLMProvider) -> list[AgentResult]:
    results: list[AgentResult] = []
    for agent in agents:
        started = time.monotonic()
        tctx = ToolContext(db=db, access=ctx, agent_key=agent.key, conversation_id=conversation_id, unit_id=unit_id,
                           project_id=project_id, provider=provider.name, model=provider.model)
        try:
            with db.begin_nested():
                res = agent.run(tctx, message, history, provider)
        except Exception as e:  # one department failing must not sink the others
            log.exception("Agent %s failed", agent.key)
            res = AgentResult(agent.key, agent.name, "error", f"{agent.name} is unavailable right now.",
                              error=f"{type(e).__name__}: {e}"[:500])
        db.add(AgentExecutionLog(
            conversation_id=conversation_id, user_id=ctx.user_id, agent_key=agent.key, event="agent_run",
            output_summary={"status": res.status, "tool_calls": res.tool_calls, "drafts": res.draft_ids,
                            "usage": res.usage},
            status="ok" if res.status in ("ok", "refused") else "error", error=res.error,
            latency_ms=int((time.monotonic() - started) * 1000), provider=provider.name, model=provider.model))
        results.append(res)
    db.flush()
    return results
