"""Agent registry: the single list of department agents. Adding an agent = implement a toolset, subclass
`BaseAgent`, add it here. `sync_registry` mirrors the manifest into the `agents` / `agent_tools` tables."""

from __future__ import annotations

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.agents.base_agent import BaseAgent
from app.agents.billing_agent import BillingAgent
from app.agents.community_agent import CommunityAgent
from app.agents.concierge_agent import ConciergeAgent
from app.agents.essential_services_agent import EssentialServicesAgent
from app.agents.household_agent import HouseholdAgent
from app.agents.property_agent import PropertyAgent
from app.core.scope import AccessContext
from app.orchestrator.models import Agent, AgentTool

AGENTS: list[BaseAgent] = [PropertyAgent(), CommunityAgent(), EssentialServicesAgent(), HouseholdAgent(),
                           ConciergeAgent(), BillingAgent()]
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
