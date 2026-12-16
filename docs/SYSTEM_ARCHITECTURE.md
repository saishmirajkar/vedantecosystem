# System Architecture — Above Studio Residential AI Ecosystem

## 1. Purpose

A residential operations and living platform for the **post-handover** life of a real-estate project. It connects
three primary groups — the **Owner** (developer / builder / FM firm), the **Manager** (property / facility / community
manager) and the **Resident** — plus supporting operational staff (gate staff, concierge desk; maintenance work goes to the in-house team or vendor firms, which the manager assigns and records — neither has a login in the Vedant edition)
around one source of truth (PostgreSQL) and one intelligence layer (department AI agents + a central orchestrator).

The product is generic: no client name, branding, project or business rule is hardcoded. Everything client-specific
lives in configuration (company settings, project settings, charge rules, SLA policies, catalogs, roles).

## 2. Deployment model

* **One dedicated deployment per client** (developer/builder/FM firm): its own database, object storage bucket, Redis,
  secrets, AI keys and configuration. There is no shared multi-tenant production database across clients.
* **Within a deployment, data is multi-project.** The critical isolation boundary inside a deployment is
  project → tower → unit, enforced by the **Scope Resolver** (see §5).
* The `companies` table exists (normally exactly one row per deployment) so that branding, tax, currency and locale are
  data, not code.

```
                 ┌──────────────────────── one client deployment ─────────────────────────┐
  Browser (PWA)  │  frontend (React SPA, nginx) ──► backend (FastAPI, /api/v1)             │
  Owner/Manager/ │                                   │   │     │                            │
  Resident/Staff │                                   │   │     └──► Anthropic API (Claude)  │
                 │                         PostgreSQL ◄┘   └──► Redis ◄── Celery worker/beat │
                 │                                   └──► S3-compatible storage (MinIO)    │
                 │                     adapters: payment · email/SMS/WhatsApp · access ctrl │
                 └─────────────────────────────────────────────────────────────────────────┘
```

## 3. Technology choices (and why)

| Concern | Choice | Reasoning |
|---|---|---|
| API | Python 3.12+, FastAPI, Pydantic v2 | Typed request/response contracts, OpenAPI generation for free, mature ecosystem. |
| ORM / DB access | SQLAlchemy 2.0 (**synchronous**, psycopg 3) | One service layer shared by API handlers *and* Celery tasks; explicit transactions; simpler, deterministic tests. Per-client deployments do not need async-level concurrency; FastAPI runs sync endpoints in a thread pool. |
| Migrations | Alembic | Standard for SQLAlchemy; supports upgrade/downgrade. |
| Database | PostgreSQL 16 | Source of truth. Uses `btree_gist` exclusion constraints (amenity double-booking), partial unique indexes, `NUMERIC` money, `timestamptz`. |
| Background jobs | Celery + Celery Beat on Redis | Recurring generation (subscriptions, PM, invoices), reminders, SLA breach detection, pass expiry, retention. Every job is idempotent (DB unique constraints are the backstop). |
| Files | Storage interface: local filesystem (dev/test) and S3-compatible (MinIO/S3) | Private objects only; downloads via short-lived signed URLs. |
| Password hashing | argon2id (`argon2-cffi`) | Current OWASP recommendation. |
| Tokens | Short-lived JWT access token (Bearer) + opaque rotating refresh token (hashed in DB, httpOnly cookie) | Access token never persisted by the SPA; refresh reuse detection revokes the token family. |
| AI | Anthropic Messages API (Claude), manual tool loop, behind a `LLMProvider` interface | Manual loop is required for human-in-the-loop confirmation/approval, per-tool authorisation and audit. Offline (rule-based) and scripted providers allow running without a key and deterministic tests. |
| Frontend | React 19, TypeScript strict, Vite, Tailwind CSS v4, shadcn/ui-style components (Radix primitives), React Router, TanStack Query, Recharts, `qrcode` | Requested stack; components are copied into the repo (shadcn model), no heavyweight UI kit. |
| Deployment | Docker / Docker Compose, env-based configuration | Same images for every client; configuration differs. |

## 4. Backend structure

```
backend/app/
  core/            config, db session, security (hashing, tokens), scope resolver, errors, deps,
                   idempotency, audit helper, pagination, state machines, time utilities
  modules/
    platform_core/ company, projects, towers, units, common areas, parking, users, roles, permissions,
                   role assignments, occupancy (ownerships, tenancies, households, members, move events),
                   vendors, settings, audit log, attachments, approvals (generic human approval engine)
    notifications/ in-app notifications, preferences, quiet hours, channel adapters
    billing/       charge types/rules, cycles, invoices, ledger, payments, gateway events, receipts, waivers
    property/      service requests, work orders, SLA, defects (DLP), assets, PM, AMC, inspections, meters
    community/     amenities & bookings, visitor passes, gate, notices, polls, events, incidents, emergency contacts
    essential_services/ catalog, providers, slots, orders, subscriptions, day sheet, proofs
    household/     household profile, domestic staff, attendance, vehicles, pets, appliances, reminders, documents
    concierge/     request types, requests, quotes, partners
    reports/       report registry (CSV export) and role dashboards
  ai_tools/        typed, permission-aware tools per department + billing toolset (READ / DRAFT / EXECUTE)
  agents/          base agent + 5 department agents
  orchestrator/    main agent, registry, intent router, dispatcher, context manager, response builder,
                   approval/confirmation manager, LLM providers
  integrations/    payment gateway, notification channels, storage, access-control (interface only)
  workers/         Celery app, beat schedule, task wrappers around idempotent service functions
```

Each domain module follows the same pattern:

* `models.py` — SQLAlchemy models (tables owned by that module only).
* `schemas.py` — Pydantic request/response models.
* `service.py` — business logic, state machines, invariants. **All writes go through services.** Services receive an
  `AccessContext` and enforce permission + scope; they never trust IDs from the client without checking scope.
* `router.py` — thin HTTP layer: parse, call service, serialise. No business logic.

A separate repository layer was deliberately **not** introduced: SQLAlchemy 2.0's `select()` API already is the
repository abstraction, and an extra layer would mostly forward calls. Query helpers that need reuse live in the
service module or in `core/scope.py` (scope filtering).

Modules depend on `platform_core` and `billing` (to post charges) and `notifications`; pillars never import each
other's services except through narrow, documented functions (e.g. household domestic staff → community gate passes,
appliance reminder → essential-services order or property request is coordinated by the orchestrator/UI as separate
actions).

## 5. Authorisation: the Scope Resolver

Every request resolves an `AccessContext` from the authenticated user (never from request bodies or AI messages):

* `grants`: list of `(role, permissions, scope_type, scope_id)` from `user_role_assignments`, where
  `scope_type ∈ {company, project, tower, unit}`. A grant may carry a `permission_limit` (used for delegated
  household-member and tenant permissions) — effective permissions = role permissions ∩ limit.
* `ctx.can(perm, project_id, tower_id=None, unit_id=None)` — single decision function.
* `ctx.apply(stmt, Model, perm)` — adds the equivalent WHERE clause to any query on a scoped model
  (`project_id`, optional `tower_id`, optional `unit_id` columns).
* Out-of-scope reads return **404, not 403**, so the API never confirms that a record exists.

Rules (also in `ROLES_AND_PERMISSIONS.md`):

| Grant scope | Covers |
|---|---|
| company | everything in the deployment |
| project | rows whose `project_id` matches |
| tower | rows whose `tower_id` matches, or whose `unit_id` is a unit of that tower; project-level content (notices, amenities, catalog…) of that project for "project content" permissions only |
| unit | rows whose `unit_id` matches; project-level content of the unit's project for "project content" permissions only |

The AI layer uses the same `AccessContext`; tools are executed with it, so the model can neither widen nor choose scope.

## 6. Cross-cutting services

* **Audit log** — `audit_logs` row for every create/update/status change/approval/AI action (actor, action, entity,
  entity id, project, before/after summary, request id). Written in the same transaction as the change.
* **Idempotency** — `Idempotency-Key` header on create endpoints that create financial, booking, order or pass
  records; request hash stored; a replay returns the original response; same key + different body → 409. DB unique
  constraints are the second line of defence for background jobs.
* **Approvals** — a generic engine (`approvals` table + handler registry). A handler declares the action type, the
  permission required to approve and an `execute(params)` function. Params are hashed; approval binds to the hash and
  expires; execution outcome is recorded. Used for high-value work orders, waivers, approval-required amenity bookings,
  tenant onboarding.
* **Notifications** — in-app records + channel adapters (email: console/SMTP; SMS/WhatsApp/push: mock). Per-user
  preferences and quiet hours; urgent notices bypass quiet hours.
* **Attachments** — type/size validation, malware-scan hook (interface, pass-through in dev), private storage,
  signed URLs, linked to an owning entity and scope.
* **State machines** — each lifecycle entity declares an allowed-transitions table in its service; illegal
  transitions are rejected with 409 and every transition writes an event row + audit entry.

## 7. AI architecture (summary — details in `AGENT_ARCHITECTURE.md`)

* Five department agents (Property, Household, Concierge, Essential Services, Community) + a Billing toolset owned
  by the billing module.
* Tools are typed (Pydantic), classified READ / DRAFT / EXECUTE, check permission and scope with the trusted
  `AccessContext`, return structured output and are audited.
* DRAFT tools never write domain data; they create an `action_drafts` row bound to a hash of the exact parameters.
  The user confirms via `POST /ai/drafts/{id}/confirm`, which runs the EXECUTE path through the same domain service
  the UI uses (so the same validation, permission, idempotency and audit apply).
* The orchestrator routes requests to agents, consolidates structured results into cards, and never touches domain
  data itself. Agents never call each other.

## 8. Frontend architecture

One React codebase, one design system, four role shells: **OwnerShell** (desktop, analytics-dense),
**ManagerShell** (desktop/tablet, operations), **ResidentShell** (mobile-first, bottom nav, PWA-ready) and
**StaffShell** (technician / gate / desk, mobile-first). The shell is chosen from the user's roles after login; users
with several roles can switch. The AI Command Center is a full page plus a persistent launcher in every shell. All
data comes from the API via TanStack Query; no secrets in the frontend.

## 9. Environments

* `development` — local Postgres/Redis/MinIO via Docker Compose; offline AI provider unless `ANTHROPIC_API_KEY`
  is set; mock payment gateway (clearly labelled SANDBOX); console email.
* `demo` — like production but seeded with the synthetic "Demo Residency"; UI shows a **DEMO DATA** badge
  (`DEMO_MODE=true`).
* `production` — real secrets, S3, SMTP, real gateway credentials (adapter must be implemented per gateway).

## 10. Out of scope (architecture kept open)

Sales/CRM/leasing, construction management, full GL accounting/payroll/HR, public marketplace, native mobile apps,
real IoT/access-control devices (only the adapter interface exists), real payment capture (only sandbox/mock provider).
New departments (e.g. a future Leasing agent) are added by registering a new agent + toolset; the orchestrator needs no
changes.
