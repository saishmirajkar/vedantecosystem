"""Agent registry: the single list of department agents. Adding an agent = implement a toolset, subclass
`BaseAgent`, add it here. This edition runs the six property factor agents. `sync_registry` mirrors the manifest into the `agents` / `agent_tools` tables."""

from __future__ import annotations

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.agents.base_agent import BaseAgent
from app.agents.factor_agents import FACTOR_AGENTS
from app.core.scope import AccessContext
from app.orchestrator.models import Agent, AgentTool

AGENTS: list[BaseAgent] = list(FACTOR_AGENTS)
BY_KEY: dict[str, BaseAgent] = {a.key: a for a in AGENTS}


def get_agent(key: str) -> BaseAgent | None:
    return BY_KEY.get(key)


def available_agents(access: AccessContext) -> list[BaseAgent]:
    return [a for a in AGENTS if a.is_available(access)]


def sync_registry(db: Session) -> None:
    for a in AGENTS:
        row = db.get(Agent, a.key) or Agent(key=a.key)
        row.name, row.department, row.description, row.version = a.name, a.key, a.description, a.version
        row.status, row.required_permission, row.is_core_toolset = "active", a.required_permission, a.is_core_toolset
        row.roles_allowed = []
        db.add(row)
        db.flush()
        db.execute(delete(AgentTool).where(AgentTool.agent_key == a.key))
        for t in a.tools:
            db.add(AgentTool(agent_key=a.key, name=t.name, kind=t.kind.value, required_permission=t.permission,
                             description=t.description))
    db.flush()
