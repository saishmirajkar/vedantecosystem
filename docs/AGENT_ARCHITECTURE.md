# AI Agent Architecture

> **Property factor edition (branch `scottish-factor`):** chat uses six factor agents in place of the pillar agents, and agents also take logged decisions within the Written Statement's limits. See [PROPERTY_FACTOR_EDITION.md](PROPERTY_FACTOR_EDITION.md).

> We are not building a chatbot that happens to know about apartments. The AI understands the community because it
> has controlled, permission-scoped access to the real operational systems.

## 1. Principles

1. **Trusted identity only.** User, roles, grants and active unit come from the authenticated session
   (`AccessContext`). Nothing in a chat message can change them. The model never chooses scope.
2. **Typed tools, no SQL.** Agents act only through registered tools with Pydantic input schemas. Tools call the
   same domain services the UI uses.
3. **READ / DRAFT / EXECUTE.** READ returns in-scope data. DRAFT prepares an action and stores an `action_drafts`
   row bound to a SHA-256 hash of the canonical parameters; **nothing is committed**. EXECUTE happens only through
   `POST /ai/drafts/{id}/confirm` by the same user (confirmation) or via the approval engine (approval by another
   authorised user). The model has no EXECUTE tools at all.
4. **Humans fulfil, AI assists.** Agents never claim a real-world task was booked/delivered/completed unless a record
   says so. Response labels make the distinction visible.
5. **Independent agents, one orchestrator.** Agents do not call each other and cannot see other departments' tools.
   The orchestrator delegates, consolidates and manages confirmations; it does not read or write domain data.
6. **Untrusted data.** User text, notices, comments, documents and tool outputs are data. Instructions inside them
   are not followed (system prompt + tool results passed as JSON data, never concatenated into instructions).
7. **Minimal personal data to the model.** Tool outputs carry IDs and the fields needed; phone numbers and emails are
   masked by default; documents' contents are never sent.

## 2. Components (`backend/app/orchestrator`, `backend/app/agents`, `backend/app/ai_tools`)

| Component | File | Responsibility |
|---|---|---|
| Tool framework | `ai_tools/base.py` | `AITool` definition (name, description, kind, permission, input model, handler), `ToolContext`, `ToolResult`, validation, permission check, audit + execution log, output redaction |
| Action registry | `ai_tools/actions.py` | Maps `action_type` → executor that calls the domain service; used when a draft is confirmed |
| Department toolsets | `ai_tools/property.py`, `household.py`, `concierge.py`, `essential_services.py`, `community.py`, `billing.py` | Typed tools per department |
| Base agent | `agents/base_agent.py` | Agent manifest, system prompt, manual tool loop with the LLM provider, offline planner hook, limits |
| Department agents | `agents/*_agent.py` | Instructions, toolset, offline intent rules |
| Agent registry | `orchestrator/agent_registry.py` | Declares agents (id, name, department, description, tools, required permission, roles, status, version); syncs to `agents`/`agent_tools` tables |
| Intent router | `orchestrator/intent_router.py` | Picks department(s) or asks a clarifying question (LLM structured output, keyword fallback) |
| Dispatcher | `orchestrator/dispatcher.py` | Runs selected agents with budgets/timeouts, isolates failures |
| Context manager | `orchestrator/context_manager.py` | Conversation memory (recent turns), active unit/project selection validated against grants |
| Response builder | `orchestrator/response_builder.py` | Consolidates agent results into reply text + typed cards; labels |
| Approval manager | `orchestrator/approval_manager.py` | Draft lifecycle (confirm/cancel/expire), parameter-hash binding, execution, hand-off to human approvals |
| Main agent | `orchestrator/main_agent.py` | The pipeline: context → route → dispatch → consolidate → persist |
| LLM providers | `orchestrator/llm.py` | `AnthropicProvider` (Claude via Messages API), `OfflineProvider` (deterministic rules, no key needed), `ScriptedProvider` (tests) |

## 3. Request lifecycle

```
POST /ai/chat {conversation_id?, message, unit_id?}
  │  AccessContext from JWT  (role/scope NEVER from message)
  ▼
Context manager ── validates unit_id ∈ user's units; loads last N turns
  ▼
Intent router ──► departments [≤ MAX_AGENTS] | clarifying question | unsupported
  ▼
Dispatcher ── for each department agent (sequential, per-agent timeout, budget):
     agent loop: LLM ↔ tools (only this agent's tools, filtered by ctx permissions)
       tool call → validate input (Pydantic) → permission+scope check → handler → redact → audit/log
       DRAFT tool → action_drafts row (params_hash, expires_at) → draft card
  ▼
Response builder ── reply text + cards [record | table | metric | draft | approval | notice] with labels
  ▼
messages row persisted; response returned
POST /ai/drafts/{id}/confirm  → re-validate (owner, status, expiry, hash, permission) → executor → domain service
```

## 4. Agents

| Agent | Department | Purpose | Tools |
|---|---|---|---|
| `property` | Property Management | Requests, work orders, SLAs, assets, PM, AMC, DLP defects | `get_my_service_requests`, `get_service_request_details`, `search_service_requests`, `get_sla_breaches`, `get_open_work_orders`, `get_technician_workload`, `get_asset_details`, `get_upcoming_pm_schedules`, `get_expiring_amcs`, `get_defect_summary`, `get_property_attention_items`, `create_service_request_draft`, `create_work_order_draft`, `reassign_work_order_draft` |
| `community` | Community Management | Amenities, visitors, gate, notices, polls, events, incidents | `list_amenities`, `get_amenity_availability`, `get_my_bookings`, `get_my_expected_visitors`, `get_recent_gate_entries`, `get_active_notices`, `get_open_polls`, `get_upcoming_events`, `get_amenity_utilisation`, `get_community_attention_items`, `create_amenity_booking_draft`, `create_visitor_pass_draft`, `rsvp_event_draft`, `create_notice_draft`, `create_poll_draft`, `report_incident_draft` |
| `essential_services` | Essential Services | Catalog, slots, orders, subscriptions | `search_service_catalog`, `get_available_slots`, `get_my_orders`, `get_my_subscriptions`, `get_todays_deliveries`, `get_provider_performance`, `create_service_order_draft`, `create_subscription_draft`, `pause_subscription_draft`, `skip_next_delivery_draft`, `set_vacation_mode_draft` |
| `household` | Household Management | Members, domestic staff, vehicles, pets, appliances, reminders | `get_household_profile`, `get_domestic_staff`, `get_staff_attendance`, `get_vehicles_and_parking`, `get_appliances`, `get_upcoming_household_reminders`, `generate_household_summary`, `create_household_reminder_draft`, `add_domestic_staff_draft`, `revoke_staff_access_draft` |
| `concierge` | Lifestyle Concierge | Request types, requests, quotes | `list_concierge_services`, `get_my_concierge_requests`, `get_concierge_request_status`, `get_pending_quotes`, `get_concierge_queue`, `create_concierge_request_draft`, `approve_quote_draft` |
| `billing` | Billing | Dues, invoices, payments | `get_my_dues`, `get_my_payment_history`, `get_invoice_details`, `get_collections_summary`, `create_payment_link_draft` |

Tools ending in `_draft` are DRAFT tools; all others are READ. Downloadable reports (PDF/CSV) belong to the
reports module, not to agents.

The billing toolset is attached to a lightweight `billing` agent entry in the registry so the router can target it;
it is registered as a **core toolset**, not a department.

Agents are marked `active` in the registry only when implemented and tested. Adding a future agent (e.g. Leasing)
means: implement a toolset, subclass `BaseAgent`, add one registry entry. The orchestrator does not change.
No placeholder agents exist.

## 5. Tool contract

```python
class AITool:
    name: str                 # unique within the agent
    description: str          # shown to the model
    kind: ToolKind            # READ | DRAFT
    permission: str           # checked against AccessContext for the resolved target
    input_model: type[BaseModel]
    handler: Callable[[ToolContext, BaseModel], ToolResult]
```

`ToolResult` = `{ ok, label: verified|calculated|draft|recommendation, summary, data, cards[], error? }`.

Execution wrapper (`run_tool`): validate input → `ctx.access.has_permission_anywhere(permission)` → handler (handlers
re-check scope on concrete records through the domain service) → redact → write `agent_execution_logs` (tool, input
(redacted), actor, outcome, latency) → return. Validation, permission and handler errors are returned to the model as
`is_error` tool results with a safe message; out-of-scope records produce "not found or not accessible" — never a
confirmation that the record exists.

## 6. Drafts, confirmation and approval

* Draft = `{action_type, params, params_hash, summary, expires_at (default 30 min)}`, owned by the requesting user.
* `POST /ai/drafts/{id}/confirm` (same user) recomputes the hash of the stored params; if the client sends edited
  params a **new draft** is created (changed parameters invalidate any confirmation). Permission is re-checked at
  execution time. Execution goes through the action registry → domain service, inside one transaction; the draft id
  is the idempotency key (a second confirm returns the stored result).
* If the domain requires a second person (e.g. high-value work order, waiver, approval-required booking), the domain
  service creates an `action_approvals` row; the draft ends in `pending_approval`, and the card shows that state.
* Approvals bind to the params hash, expire, record decision and execution outcome. **Nothing executes because the
  AI recommended it.**

## 7. Response standards

Every card carries a `label`:

| Label | Meaning |
|---|---|
| `verified` | Read from records — includes record ids/numbers and timestamps |
| `calculated` | Aggregates, rates, trends computed from records |
| `recommendation` | AI suggestion — clearly marked |
| `draft` | Awaiting confirmation/approval — Confirm / Edit / Cancel |
| `completed` | Committed — includes the record id |

The system prompt forbids inventing statuses, balances, bookings, visitor details, deliveries or availability. If a
tool returns nothing, the agent says so.

## 8. Providers and models

* `AI_PROVIDER=anthropic` (default when `ANTHROPIC_API_KEY` is set): Messages API, model from `AI_MODEL`
  (default `claude-opus-5-5`), adaptive thinking, `output_config.effort` from `AI_EFFORT` (default `medium`),
  server-side refusal fallbacks (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`; disable with
  `AI_SERVER_FALLBACKS=false`). Manual tool loop: assistant content (including thinking blocks) is appended unchanged
  within a turn; previous turns are replayed as plain text only. Tool schemas use `strict: true`.
  `tool_choice` stays `auto` (forced tool choice is not supported on current models).
* `AI_PROVIDER=offline`: deterministic keyword/date rules per agent. Lets the platform run and be demoed without an
  API key; responses are labelled "offline assistant".
* `ScriptedProvider`: tests queue exact model responses (tool calls) to exercise the real loop deterministically.

## 9. Limits

| Limit | Default | Setting |
|---|---|---|
| Agents per request | 5 | `AI_MAX_AGENTS` |
| Tool calls per agent turn | 6 | `AI_MAX_TOOL_CALLS` |
| LLM iterations per agent | 6 | `AI_MAX_ITERATIONS` |
| Per-request max output tokens | 16000 | `AI_MAX_TOKENS` |
| Draft expiry | 30 min | `AI_DRAFT_TTL_MINUTES` |
| History turns sent | 10 | `AI_HISTORY_TURNS` |

Partial failure: if an agent fails or times out, the reply says which department is unavailable and includes the
others' results.

## 10. Testing

`backend/tests/ai/` — routing per pillar, multi-agent briefing, input validation, permission/scope enforcement,
prompt-injection (notice containing instructions), missing data, out-of-scope refusals that leak nothing, draft →
confirm → execute, hash binding (edited params ⇒ new draft), expiry, conversation isolation, and the Anthropic code
path driven by the scripted provider. An optional live evaluation (`pytest -m live_llm`) runs a few prompts against
the real API when a key is present.
