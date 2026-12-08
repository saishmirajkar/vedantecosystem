"""AI Command Center API: chat, conversations, agents, drafts and suggestions."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import NotFound, _body
from app.core.ratelimit import hit
from app.core.scope import AccessContext
from app.orchestrator import agent_registry, approval_manager, context_manager, main_agent
from app.orchestrator.llm import get_provider
from app.orchestrator.models import Conversation, Message
from app.orchestrator.schemas import ChatIn, ChatOut, ConversationDetail, ConversationOut, DraftConfirmIn, MessageOut

router = APIRouter(prefix="/ai", tags=["ai"])

PERM = "access_ai_command_center"


def _ai_ctx(ctx: AccessContext = Depends(get_ctx)) -> AccessContext:
    ctx.require_anywhere(PERM)
    return ctx


@router.post("/chat", response_model=ChatOut)
def chat(data: ChatIn, ctx: AccessContext = Depends(_ai_ctx), db: Session = Depends(get_db)):
    hit("ai_chat", str(ctx.user_id), limit=30, window_seconds=60)
    return main_agent.handle_chat(db, ctx, data)


@router.get("/conversations", response_model=list[ConversationOut])
def conversations(ctx: AccessContext = Depends(_ai_ctx), db: Session = Depends(get_db)):
    return list(db.execute(select(Conversation).where(Conversation.user_id == ctx.user_id,
                                                      Conversation.is_archived.is_(False))
                           .order_by(Conversation.updated_at.desc()).limit(100)).scalars())


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def conversation(conversation_id: uuid.UUID, ctx: AccessContext = Depends(_ai_ctx), db: Session = Depends(get_db)):
    conv = context_manager.get_conversation(db, ctx, conversation_id)
    msgs = db.execute(select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at)
                      ).scalars()
    out = ConversationDetail.model_validate(conv)
    out.messages = [MessageOut.model_validate(m) for m in msgs]
    return out


@router.delete("/conversations/{conversation_id}", status_code=204)
def archive_conversation(conversation_id: uuid.UUID, ctx: AccessContext = Depends(_ai_ctx),
                         db: Session = Depends(get_db)):
    context_manager.get_conversation(db, ctx, conversation_id).is_archived = True


@router.get("/agents")
def agents(ctx: AccessContext = Depends(_ai_ctx)):
    provider = get_provider()
    return {"provider": provider.name, "model": provider.model,
            "agents": [a.manifest(ctx) for a in agent_registry.available_agents(ctx)]}


@router.get("/agents/{key}")
def agent(key: str, ctx: AccessContext = Depends(_ai_ctx)):
    a = agent_registry.get_agent(key)
    if a is None or not a.is_available(ctx):
        raise NotFound()
    return a.manifest(ctx)


@router.get("/suggestions")
def suggestions(ctx: AccessContext = Depends(_ai_ctx)):
    out = []
    for a in agent_registry.available_agents(ctx):
        out.extend({"agent": a.key, "prompt": s} for s in a.suggestions[:2])
    return out[:8]


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: uuid.UUID, ctx: AccessContext = Depends(_ai_ctx), db: Session = Depends(get_db)):
    return approval_manager.draft_out(approval_manager.get_draft(db, ctx, draft_id))


@router.post("/drafts/{draft_id}/confirm")
def confirm_draft(draft_id: uuid.UUID, request: Request, data: DraftConfirmIn | None = None,
                  ctx: AccessContext = Depends(_ai_ctx), db: Session = Depends(get_db)):
    outcome = approval_manager.confirm_draft(db, ctx, draft_id, data.params if data else None)
    if outcome.error is not None:
        # returned (not raised) so the draft's failed/expired state is committed
        e = outcome.error
        body = _body(request, e.code, e.message, e.details)
        body["draft"] = approval_manager.draft_out(outcome.draft)
        return JSONResponse(status_code=e.status_code, content=body)
    if outcome.replacement is not None:
        return {"draft": approval_manager.draft_out(outcome.replacement), "replaced": str(outcome.draft.id),
                "requires_confirmation": True}
    return {"draft": approval_manager.draft_out(outcome.draft), "requires_confirmation": False}


@router.post("/drafts/{draft_id}/cancel")
def cancel_draft(draft_id: uuid.UUID, ctx: AccessContext = Depends(_ai_ctx), db: Session = Depends(get_db)):
    return {"draft": approval_manager.draft_out(approval_manager.cancel_draft(db, ctx, draft_id))}
