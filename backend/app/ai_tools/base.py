"""AI tool framework: typed tools, the execution wrapper, redaction and strict JSON schemas.

Every capability an agent has is an `AITool`. A tool is either READ (returns in-scope data) or DRAFT (prepares an
action and stores an `action_drafts` row; nothing is committed to the domain). There are no EXECUTE tools: drafts
execute only when the user confirms them (`orchestrator.approval_manager`).

`run_tool` is the single entry point: validate the input with Pydantic → check the tool's permission against the
trusted `AccessContext` → run the handler inside a savepoint (handlers call the same domain services as the API, which
re-check scope on concrete records) → redact → write `agent_execution_logs` → return a `ToolResult`.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, Forbidden, NotFound
from app.core.scope import AccessContext
from app.core.utils import mask_email, mask_phone
from app.modules.platform_core.models import Project, Unit
from app.orchestrator.models import ActionDraft, AgentExecutionLog

log = logging.getLogger("above.ai")

MAX_LIST_ITEMS = 25  # rows sent to the model per list; the UI card may carry the same rows


class ToolKind(StrEnum):
    READ = "read"
    DRAFT = "draft"


class ToolError(Exception):
    """A safe, user-facing problem (missing selection, nothing to act on). Shown to the model as an error result."""


Handler = Callable[["ToolContext", Any], "ToolResult"]


@dataclass
class AITool:
    name: str
    description: str
    kind: ToolKind
    permission: str
    input_model: type[BaseModel]
    handler: Handler
    #: words that make the offline planner pick this tool (READ tools with no required inputs only)
    keywords: tuple[str, ...] = ()

    def api_schema(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": strict_schema(self.input_model),
                "strict": True}

    @property
    def has_required_inputs(self) -> bool:
        return any(f.is_required() for f in self.input_model.model_fields.values())


@dataclass
class ToolContext:
    """Everything a handler may use. Identity and scope come from the authenticated session, never from the model."""

    db: Session
    access: AccessContext
    agent_key: str
    conversation_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None  # active unit, validated by the context manager
    project_id: uuid.UUID | None = None  # active project, validated by the context manager
    provider: str | None = None
    model: str | None = None
    drafts: list[ActionDraft] = field(default_factory=list)

    # -------------------------------------------------------------- selection helpers
    def unit(self, perm: str) -> Unit:
        """The unit the user is acting for: the active unit, or their only unit holding `perm`."""
        if self.unit_id:
            unit = self.db.get(Unit, self.unit_id)
            if unit is None or not self.access.can(perm, project_id=unit.project_id, tower_id=unit.tower_id,
                                                   unit_id=unit.id):
                raise ToolError("The selected unit does not allow this. Choose another unit in the unit selector.")
            return unit
        ids = self.access.unit_ids_for(perm)
        if len(ids) == 1:
            return self.db.get(Unit, next(iter(ids)))
        if not ids:
            raise ToolError("This needs a unit you belong to, and your account has none for this action.")
        raise ToolError("You belong to several units. Choose one in the unit selector and ask again.")

    def maybe_unit(self, perm: str) -> Unit | None:
        try:
            return self.unit(perm)
        except ToolError:
            return None

    def project(self, perm: str) -> Project:
        """The project in focus: the active project, else the only project where `perm` applies."""
        if self.project_id:
            if not self.access.can(perm, project_id=self.project_id):
                raise ToolError("You cannot do this in the selected project.")
            return self.db.get(Project, self.project_id)
        ids = self.access.project_ids_for(perm)
        if ids is None:
            all_ids = list(self.db.execute(select(Project.id).limit(2)).scalars())
            ids = set(all_ids)
        if len(ids) == 1:
            return self.db.get(Project, next(iter(ids)))
        if not ids:
            raise ToolError("Your account has no project where this is allowed.")
        raise ToolError("You have access to several projects. Choose one in the project selector and ask again.")

    def project_filter(self, perm: str) -> uuid.UUID | None:
        """Project to filter lists by: the active one if any, else None (the scope clause still applies)."""
        if self.project_id and self.access.can(perm, project_id=self.project_id):
            return self.project_id
        return None


@dataclass
class ToolResult:
    ok: bool
    summary: str
    label: str = "verified"  # verified | calculated | draft | recommendation | completed
    data: Any = None
    cards: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    @classmethod
    def fail(cls, message: str) -> ToolResult:
        return cls(ok=False, summary=message, error=message, label="verified")

    def model_content(self) -> str:
        """What the model sees: a JSON document (data, never instructions)."""
        if not self.ok:
            return json.dumps({"ok": False, "error": self.error})
        body = {"ok": True, "label": self.label, "summary": self.summary, "data": _trim(redact(self.data))}
        return json.dumps(body, default=_json_default)


# ===================================================================================================== cards


def table_card(title: str, rows: list[dict[str, Any]], columns: list[str], *, label: str = "verified",
               link: str | None = None, empty: str = "Nothing to show.") -> dict[str, Any]:
    return {"type": "table", "label": label, "title": title, "columns": columns,
            "rows": [{c: _plain(r.get(c)) for c in columns + ["id"] if c in r} for r in rows[:50]],
            "total": len(rows), "link": link, "empty": empty}


def record_card(title: str, fields: dict[str, Any], *, label: str = "verified", link: str | None = None,
                entity_type: str | None = None, entity_id: Any = None) -> dict[str, Any]:
    return {"type": "record", "label": label, "title": title, "fields": {k: _plain(v) for k, v in fields.items()},
            "link": link, "entity_type": entity_type, "entity_id": _plain(entity_id)}


def metric_card(title: str, metrics: dict[str, Any], *, label: str = "calculated",
                link: str | None = None) -> dict[str, Any]:
    return {"type": "metric", "label": label, "title": title,
            "metrics": {k: _plain(v) for k, v in metrics.items()}, "link": link}


# ===================================================================================================== redaction

_SECRET_KEYS = re.compile(r"(token|otp|password|secret|_hash$|signature)", re.I)
_PHONE_KEYS = re.compile(r"phone|mobile", re.I)
_EMAIL_KEYS = re.compile(r"email", re.I)


def redact(obj: Any) -> Any:
    """Mask phone numbers and emails, drop secrets (tokens, OTP hashes, signatures). Applied to everything the model
    sees and to logged tool inputs."""
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(mode="json")
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _SECRET_KEYS.search(ks):
                continue
            if _PHONE_KEYS.search(ks) and isinstance(v, str):
                out[ks] = mask_phone(v)
            elif _EMAIL_KEYS.search(ks) and isinstance(v, str):
                out[ks] = mask_email(v)
            else:
                out[ks] = redact(v)
        return out
    if isinstance(obj, list | tuple):
        return [redact(v) for v in obj]
    return obj


def _trim(obj: Any) -> Any:
    if isinstance(obj, list):
        if len(obj) > MAX_LIST_ITEMS:
            return [_trim(v) for v in obj[:MAX_LIST_ITEMS]] + [{"_truncated": len(obj) - MAX_LIST_ITEMS}]
        return [_trim(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _trim(v) for k, v in obj.items()}
    return obj


def _json_default(o: Any) -> Any:
    if isinstance(o, datetime | date):
        return o.isoformat()
    if isinstance(o, Decimal | uuid.UUID):
        return str(o)
    if isinstance(o, BaseModel):
        return o.model_dump(mode="json")
    return str(o)


def _plain(v: Any) -> Any:
    return json.loads(json.dumps(v, default=_json_default))


def to_jsonable(v: Any) -> Any:
    return _plain(v)


# ===================================================================================================== schemas

_UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength", "maxLength",
                "pattern", "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties", "default"}
_FORMATS = {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema accepted by strict tool use: every object closed, numeric/string/array constraints removed (they
    are still enforced by Pydantic when the tool runs)."""
    schema = copy.deepcopy(model.model_json_schema())

    def clean(node: Any) -> Any:
        if isinstance(node, dict):
            for key in list(node):
                if key in _UNSUPPORTED:
                    node.pop(key)
            if "format" in node and node["format"] not in _FORMATS:
                node.pop("format")
            if node.get("type") == "object" or "properties" in node:
                node["additionalProperties"] = False
                node.setdefault("properties", {})
            for v in node.values():
                clean(v)
        elif isinstance(node, list):
            for v in node:
                clean(v)
        return node

    return clean(schema)


# ===================================================================================================== execution


def run_tool(tool: AITool, tctx: ToolContext, raw: dict[str, Any] | None) -> ToolResult:
    started = time.monotonic()
    raw = raw or {}
    status, error = "ok", None
    try:
        args = tool.input_model.model_validate(raw)
    except ValidationError as e:
        msg = "; ".join(f"{'.'.join(str(p) for p in err['loc']) or 'input'}: {err['msg']}" for err in e.errors()[:5])
        result = ToolResult.fail(f"Invalid input — {msg}")
        status, error = "invalid", msg
    else:
        if not tctx.access.has_permission_anywhere(tool.permission):
            result = ToolResult.fail("The user's role does not allow this. Tell them it is not available to them.")
            status, error = "denied", f"missing permission {tool.permission}"
        else:
            result, status, error = _invoke(tool, tctx, args)
    _log(tctx, tool, raw, result, status, error, started)
    return result


def _invoke(tool: AITool, tctx: ToolContext, args: BaseModel) -> tuple[ToolResult, str, str | None]:
    try:
        with tctx.db.begin_nested():
            result = tool.handler(tctx, args)
        return result, "ok", None
    except NotFound:
        return ToolResult.fail("Not found or not accessible to this user."), "denied", "not_found"
    except Forbidden:
        return ToolResult.fail("The user's role does not allow this action on that record."), "denied", "forbidden"
    except ToolError as e:
        return ToolResult.fail(str(e)), "error", str(e)
    except AppError as e:
        return ToolResult.fail(e.message), "error", f"{e.code}: {e.message}"
    except ValidationError as e:
        msg = "; ".join(err["msg"] for err in e.errors()[:5])
        return ToolResult.fail(f"Invalid input — {msg}"), "invalid", msg
    except Exception as e:  # never leak internals to the model
        log.exception("AI tool %s failed", tool.name)
        return ToolResult.fail("This lookup failed unexpectedly. Say the information is unavailable right now."), \
            "error", f"{type(e).__name__}: {e}"[:500]


def _log(tctx: ToolContext, tool: AITool, raw: dict[str, Any], result: ToolResult, status: str, error: str | None,
         started: float) -> None:
    data = result.data
    count = len(data) if isinstance(data, list) else None
    tctx.db.add(AgentExecutionLog(
        conversation_id=tctx.conversation_id, user_id=tctx.access.user_id, agent_key=tctx.agent_key,
        event="tool_call", tool_name=tool.name, tool_kind=tool.kind.value, input_redacted=_plain(redact(raw)),
        output_summary={"summary": result.summary[:500], "count": count, "label": result.label},
        status=status, error=error, latency_ms=int((time.monotonic() - started) * 1000),
        provider=tctx.provider, model=tctx.model))
    tctx.db.flush()
