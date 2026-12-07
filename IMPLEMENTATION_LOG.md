# Implementation Log

Living record of progress. Updated at the end of every phase.

## Environment inspection (Step 1) — 2026-12-07

* Repository `vedantecosystem` was **empty** (no commits, no files). Nothing to preserve.
* Tooling available: Python 3.13, Node 22 / npm 10, uv, Docker CLI (daemon not running in the build sandbox),
  PostgreSQL 16 (local service), Redis (local service). PyPI and npm registries reachable.
* Consequence: local development/testing uses the native PostgreSQL 16 and Redis; Docker Compose files are provided
  for client deployments and local full-stack runs.

## Architecture decisions

| # | Decision | Reason |
|---|---|---|
| AD-1 | Synchronous SQLAlchemy 2.0 + psycopg 3 | Shared service layer for API and Celery; simpler transactions/tests |
| AD-2 | Module pattern models/schemas/service/router (no separate repository layer) | SQLAlchemy `select()` already abstracts persistence |
| AD-3 | Scope Resolver in `app/core/scope.py`, 404 for out-of-scope | One tested implementation; no existence leaks |
| AD-4 | Delegation via `permission_limit` on role assignments | Household-member and tenant delegation without new role types |
| AD-5 | Generic approval engine (`action_approvals` + handler registry) | One mechanism for work orders, waivers, bookings, tenancy |
| AD-6 | Agents built after all pillars on one tool framework | Consistent confirmation path; see roadmap |
| AD-7 | Staff attendance derived from `gate_entries` | Avoid double bookkeeping |
| AD-8 | Amenity rules as columns of `amenities` | One-to-one relation |
| AD-9 | Domestic staff gate access = recurring `visitor_passes` | One verification path at the gate; revoking a link revokes the pass |
| AD-10 | Ad-hoc charges: per-order invoice or `pending_charges` consolidated into the next cycle (project setting) | Both billing modes from the brief |
| AD-11 | Manual Messages-API tool loop (not Managed Agents / tool runner) | Human-in-the-loop confirmation, per-tool authorisation and audit |
| AD-12 | Offline deterministic AI provider | Platform usable and testable without an API key |

## Assumptions

* One company row per deployment; created by the setup wizard or the seed script.
* Unit numbers are unique per project (e.g. `A-1203`).
* Business dates use the project's timezone (company timezone by default).
* Tax: GST modelled as a single configurable rate per charge type; no CGST/SGST split on documents yet
  (flagged for accountant review).

* Test and demo e-mail addresses use `example.com` (reserved domains such as `.local` are rejected by the e-mail
  validator).
* Schema changes during initial development regenerate the single `0001_initial_schema` migration (nothing is
  deployed yet). After the first deployment every change gets its own migration.

## Completed

* Step 1 — environment inspection.
* Step 2 — architecture documents in `docs/`.
* Step 3 — platform foundation (`backend/`): config, DB base/mixins, error format, security helpers, scope resolver
  (`AccessContext`), audit, idempotency, rate limiting, storage (local signed URLs / S3), notification channels,
  RBAC catalogue + default roles, typed project settings, auth (password/OTP/invite/reset, rotating refresh tokens
  with reuse detection), company/projects/towers/units/common areas/parking, users & scoped role assignments with
  anti-escalation, ownerships/tenancies (owner approval)/households/members with delegated permissions, move events,
  generic approval engine, attachments, notifications, privacy requests/export/consents. All models for every pillar
  and the AI layer are defined; Alembic migrations `0001` (104 tables) and `0002` (append-only triggers, checks).

## Pending

Steps 4–13 (see `docs/DEVELOPMENT_ROADMAP.md`).

## Known bugs

None open.

Fixed during Step 3 testing:
* Residents without `view_units` could open but not list their own unit — listing now ORs in own units.
* Scope clause ignored tower grants on tables without `tower_id` and unit grants on the `units` table itself.
* Project settings accepted negative/invalid values — now constrained (ranges, HH:MM, weekdays, timezone,
  tenant permission ceiling ⊆ delegable permissions); model validation errors return 422.
* Unit-attached files fell back to project-level visibility for content permissions (neighbour leak) — fixed.
* Marking another user's notification read returned 204 — now 404.

## Test results

Step 3 (2026-12-07): `cd backend && pytest` → **38 passed** (auth 9, scope isolation 10, roles/occupancy 10,
attachments/notifications/privacy 9). `ruff check app tests` clean.

## Next steps

Step 4: billing services, router and tests (charge rules, cycles, idempotent invoice generation, ledger posting with
locked unit accounts, mock gateway with HMAC webhooks, offline payments, FIFO allocation, receipts, waivers via the
approval engine, late fees, opening balances, ad-hoc charges per_order/consolidated).
