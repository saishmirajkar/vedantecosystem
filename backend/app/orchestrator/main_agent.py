"""The orchestrator pipeline: context → route → dispatch → consolidate → persist.

The orchestrator itself never reads or writes domain data; it only delegates to department agents.
"""

from __future__ import annotations

import time

from sqlalchemy.orm import Session

from app.core.scope import AccessContext
from app.core.utils import utcnow
from app.orchestrator import agent_registry, context_manager, dispatcher, intent_router, response_builder
from app.orchestrator.llm import get_provider
from app.orchestrator.models import AgentExecutionLog, Message
from app.orchestrator.schemas import ChatIn, ChatOut, MessageOut


def handle_chat(db: Session, ctx: AccessContext, data: ChatIn) -> ChatOut:
    ctx.require_anywhere("access_ai_command_center")
    provider = get_provider()
    chat = context_manager.open_context(db, ctx, conversation_id=data.conversation_id, unit_id=data.unit_id,
                                        project_id=data.project_id, first_message=data.message)
    conv = chat.conversation
    db.add(Message(conversation_id=conv.id, role="user", content=data.message, cards=[], agents=[], status="ok"))
    db.flush()

    available = agent_registry.available_agents(ctx)
    started = time.monotonic()
    decision = intent_router.route(data.message, chat.history, available, chat.previous_agents, provider)
    db.add(AgentExecutionLog(conversation_id=conv.id, user_id=ctx.user_id, agent_key="orchestrator", event="route",
                             output_summary={"agents": decision.agent_keys, "method": decision.method,
                                             "clarify": bool(decision.clarify)},
                             status="ok", latency_ms=int((time.monotonic() - started) * 1000),
                             provider=provider.name, model=provider.model))

    if not decision.agent_keys:
        reply = response_builder.Reply(text=decision.clarify or "Could you say a bit more?", status="clarify")
    else:
        agents = [a for a in available if a.key in decision.agent_keys]
        results = dispatcher.dispatch(db, ctx, agents, data.message, history=chat.history, conversation_id=conv.id,
                                      unit_id=chat.unit_id, project_id=chat.project_id, provider=provider)
        reply = response_builder.build(results, offline=not provider.is_llm)

    msg = Message(conversation_id=conv.id, role="assistant", content=reply.text, cards=reply.cards,
                  agents=reply.agents, usage=reply.usage or None, status=reply.status)
    db.add(msg)
    conv.updated_at = utcnow()
    db.flush()
    db.refresh(msg)
    return ChatOut(conversation_id=conv.id, message=MessageOut.model_validate(msg), agents=reply.agents,
                   status=reply.status, provider=provider.name, route_method=decision.method)
