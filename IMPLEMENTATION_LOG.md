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

## Completed

* Step 1 — environment inspection.
* Step 2 — architecture documents in `docs/`.

## Pending

Steps 3–13 (see `docs/DEVELOPMENT_ROADMAP.md`).

## Known bugs

None recorded yet.

## Test results

None run yet.

## Next steps

Step 3: backend skeleton and platform foundation.
