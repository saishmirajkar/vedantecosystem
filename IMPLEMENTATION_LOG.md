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

* Billing: only units with an active ownership are billed (unsold inventory is the developer's own account).
* Billing: online payments may not exceed the outstanding amount (advance payments disabled); offline payments may,
  and the surplus becomes unallocated credit that is applied automatically to later invoices.
* Billing: one late fee per overdue cycle invoice (after the grace period), billed as an ad-hoc invoice; late fees
  carry no tax by default (accountant review).
* Billing: a "debit adjustment" is executed as an ad-hoc invoice (so it can be paid and allocated); a credit to the
  account is a waiver against a specific invoice. Negative opening balances are imported as an `opening_credit`
  payment (no receipt) so the credit is allocated like any payment.
* Billing: cancelling a charged booking/order reverses the charge (credit entry); if the invoice was already paid,
  the payment allocation is released and re-applied FIFO to other open invoices.
* Billing: a gateway success event whose amount differs from the payment is not settled; the payment moves to
  `review` and billing staff are notified.

* Property: SLA clocks run from ticket creation and do not pause while a ticket is on hold (the hold reason is
  visible to managers and in reports). Priority changes recompute the due times from the original creation time.
* Property: a work order between the manager and owner thresholds created by someone holding `approve_work_order`
  (a facility manager) counts as manager-approved; created by helpdesk it goes to the approval engine. Above the
  owner threshold, approval by `approve_high_value_work` (developer owner) is always required.
* Property: in-unit repair work orders raised from a resident request need the resident's one-time visit code to
  start and an after photo to complete. PM / common-area work needs neither.
* Property: technicians and vendors see only work orders assigned to them (or their vendor) and the linked
  requests; they can view ticket photos in their project (staff), but not residents' private data.
* SQLAlchemy sessions use autoflush (read-after-write consistency inside services).
* Community: every cost-bearing resident action (paid booking, paid RSVP) must echo the fee shown to the user as
  `expected_fee`; a missing or different value returns 409 `fee_mismatch` with the current fee. This is the
  "confirmation for cost-bearing actions" rule applied at the API level (the AI layer uses the same contract).
* Community: amenity fees are per slot. Resident cancellations inside `cancellation_hours` keep the fee; earlier
  resident cancellations and any management cancellation reverse it. Deposits are recorded on the booking only
  (no deposit capture: payments are sandbox-only and deposits are out of scope for the ledger).
* Community: bookings needing approval are not billed until approved (`amenity_booking.approve` handler).
* Community: walk-in visitors are approved in-app only by residents of that unit (`approve_visitor` on a unit grant).
  A guard records a phone confirmation separately (`phone_approved` / `phone_rejected`) so the audit shows who
  decided. Unanswered walk-ins become `timed_out` after `walkin_approval_timeout_minutes`; only the phone path can
  then decide. Walk-in approval is requested when the entry is logged, so the spec's separate `request-approval`
  endpoint is not needed.
* Community: pass codes are unique among *active* passes per project (partial unique index); collisions are retried.
  Guards never see the code or QR token of a pass (only verify it) and see masked phone numbers.
* Community: poll `voting_basis=unit` means one ballot per unit shared by all its residents (unique voter_key);
  `resident` means one per person. Staff cannot vote. Results follow `results_visibility` for residents; staff always
  see live counts.
* Community: event RSVP fees are billed per attendee under the `misc` charge type; changing the head count reverses
  the old charge and bills the new one; cancelling the event reverses all charges.
* Community: the resident directory is opt-in per field and lists only users with an active unit grant.
* Fee confirmation (`FeeChanged` / `check_fee`) lives in `billing.service` and is shared by all pillars.
* Essential services: delivery items close at the provider's `cutoff_time` the day before *and* `lead_time_hours`
  before the slot (or midnight); home visits (`is_visit`) use the lead time only, so same-day visits are possible.
* Essential services: orders are billed when delivery is proven (4-digit OTP sent to residents at dispatch, or a
  `delivery_proof` photo uploaded by the delivering staff member), never at placement. Each item is its own invoice
  line (`billing.post_charges`, one invoice per order in per_order mode) so items can be reversed individually.
  Five wrong OTPs lock OTP proof for that order; the failed attempts are committed (the endpoint returns 422 without
  rolling back) so the limit cannot be bypassed.
* Essential services: providers and catalog items are company-level master data; editing a provider or its items
  requires `manage_service_catalog` on every project it is assigned to. Prices are locked into subscriptions at
  creation; later catalog price changes apply to new orders/subscriptions only.
* Essential services: subscription changes (skip, vacation, pause, edit, cancel) take effect from the first date
  whose cut-off has not passed; orders inside the cut-off stay. Generation is idempotent (unique subscription +
  occurrence date) and revives orders cancelled by pauses or schedule edits when the date becomes deliverable
  again. `resume` ends open-ended pauses only; planned skips and vacations stay.
* Household: data belongs to the *current* household of a unit; a previous household's vehicles, staff and documents
  are not shown to the next occupant. Building staff do not see household data; gate staff can only look up which
  unit a vehicle registration belongs to (audited).
* Household: a domestic staff member is matched by phone within the project, so one person can work for several
  households with a separate recurring gate pass (multi-use, 365 days) per household; households only see a count
  of other households, never which. Suspend/resume/revoke act on that household's pass; resume draws a new code if
  the old one was reused meanwhile. Attendance is derived from gate entries.
* Household: documents are `household` (current household members with `view_household_private`) or `owners`
  (owner roles only), so a non-resident owner and an occupying tenant never see each other's files. The raw
  attachment purpose `household_document` is never served by the generic attachments endpoint.
* Household: free-text names/titles reject long digit runs and PAN-like codes (no government ID numbers stored).
* Household: appliance service and warranty reminders, pet vaccination and document expiry reminders are created
  and kept in sync automatically; marking an appliance-service reminder done records the service as done today.
  The reminder job notifies once per due date, `notify_days_before` ahead.
* Concierge: default request types are company-wide (`project_id` NULL); company-wide types can only be created
  or edited by a company-level catalog manager, project types by that project's managers. Request details are
  validated against the type's field schema (unknown keys rejected, so card/ID numbers cannot be smuggled in as
  extra fields). Free-form types accept a single `description`.
* Concierge: fixed-price types require `expected_fee` at submission; quote / pass-through types require the
  resident to accept a quote by its `params_hash` (or exact `expected_total`); a new quote supersedes the previous
  one and staff cannot accept on a resident's behalf. Work cannot start on quote-priced requests before
  acceptance. Billing happens at fulfilment only: pass-through amounts untaxed, service fee taxed (two invoice
  lines, `concierge_request` and `concierge_service_fee`).
* Concierge: residents may cancel until work starts; after that only staff can. Partner identity, assignee and SLA
  state are staff-only fields. SLA breaches are escalated once (recorded as a request event).
* Essential services: vendor/provider staff (StaffProfile with `vendor_id` or `service_provider_id`) fulfil only their
  own provider's orders; in-house desk staff fulfil all orders in their project.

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

* Step 4 — resident billing: charge types/rules (overlap protection), billing cycles with idempotent generation
  (unique unit+cycle, re-run fills gaps), append-only ledger with locked running balances, ad-hoc pillar charges
  (`post_charge` per_order/consolidated, idempotent per source) and reversals, mock gateway (HMAC-signed webhooks,
  event de-duplication, amount checks, sandbox checkout), offline payments (duplicate reference guard, reversal for
  bounced cheques), FIFO allocation with automatic credit application, receipts, waivers/debit adjustments via the
  approval engine (no self-approval), late fees, opening-balance import with dry run, dues and collections summary.

* Step 5 — property management: ticket categories with keyword suggestion, deterministic priority rules (safety
  keywords -> urgent), SLA policies (project/category/priority fallback, business hours, holidays), ticket state
  machine (acknowledge/schedule/hold/resume/resolve/cancel/reopen/confirm with rating), internal vs public comments,
  SLA breach detection with three-level escalation, auto-close, DLP defect records with repeat detection, work
  orders with threshold approvals, assignment (skill/workload suggestions), visit OTP, start/pause/complete with
  evidence, close/cancel, technician job list, assets + downtime + uptime, PM schedules generating work orders
  idempotently (with catch-up), AMC contracts with renewal reminders, inspections raising work orders, meter readings
  with anomaly detection.

* Step 6 — community management: amenities (exclusive/shared, slots, hours, advance window, blackout dates, per-unit
  limits, tower restriction, optional overdue-dues restriction), availability, bookings (exclusion constraint for
  exclusive slots, row lock for shared capacity, fee confirmation, billing via `post_charge`, approval flow,
  cancellation with refund window, check-in/complete/no-show); visitor passes (numeric code + QR token, default
  evening window, revoke), gate console (verify, pre-approved entry, walk-in resident approval, guard phone
  confirmation, timeouts, leave-at-gate parcels, exit, active/overstay list, expected list, scoped logs with
  masking), visitor data anonymisation job; notices (audience by tower/owners/tenants, scheduling job, read stats);
  polls (single/multiple, unit/resident basis, results visibility, close + auto-close job); events (RSVP with
  capacity and fees, cancellation reversal, reminder job); incidents and emergency alerts (urgent notifications to
  security and managers, transitions); emergency contacts; opt-in directory.

* Step 7 — essential services: default categories, providers with slot templates and cut-offs, project/category
  assignments, catalog with project visibility, lazily materialised slots with atomic capacity booking, one-off
  orders (single provider/category, available days, lead time/cut-off, fee confirmation), staff accept/dispatch/
  fail, resident/staff cancellation with slot release, OTP or photo proof with attempt limit, billing on delivery,
  rating with provider average and low-rating alerts, day sheet with item totals; subscriptions (daily, alternate
  days, weekly, fortnightly, monthly, custom), idempotent generation over the horizon, skip/vacation/pause/resume,
  edits and cancellation from the first changeable date.

* Step 8 — household: domestic staff with recurring gate passes, suspend/resume/revoke, schedule edits and
  attendance; vehicles with normalised unique registrations, parking-slot checks and gate lookup; pets; appliances
  with service/warranty reminders; reminders with recurrence and a notification job; document vault with
  household/owner visibility, signed downloads and soft delete; monthly summary, calendar and overview.
  Gate entries now record the domestic staff member's id.

* Step 9 — concierge: default catalog with dynamic fields, project-specific types, internal partners, requests
  with schema validation, acknowledge/assign/start/decline/cancel/fulfil/confirm with an event trail, versioned
  quotes bound to a params hash, billing on fulfilment, partner rating, low-rating alerts, SLA escalation and quote
  expiry jobs.

## Pending

Steps 10–13 (see `docs/DEVELOPMENT_ROADMAP.md`).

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

Step 9 (2026-12-08): `cd backend && pytest` → **119 passed, 0 skipped** (concierge 6 added). `ruff` clean.

Step 8 (2026-12-08): `cd backend && pytest` → **113 passed, 0 skipped** (household 10 added). `ruff` clean.

Step 7 (2026-12-08): `cd backend && pytest` → **103 passed, 0 skipped** (essential services 11 added). `ruff` clean.

Step 6 (2026-12-08): `cd backend && pytest` → **92 passed, 0 skipped** (community 21 added). `ruff check` clean.

Step 5 (2026-12-07): `cd backend && pytest` → **71 passed** (property 13 added). `ruff check` clean.

Step 4 (2026-12-07): `cd backend && pytest` → **58 passed** (billing 20 added). `ruff check` clean.

Step 3 (2026-12-07): `cd backend && pytest` → **38 passed** (auth 9, scope isolation 10, roles/occupancy 10,
attachments/notifications/privacy 9). `ruff check app tests` clean.

## Next steps

Step 10: AI tool framework (`app/ai_tools/`): typed tool registry (name, department, input/output Pydantic models,
required permission, read vs draft), scope enforcement through `AccessContext`, drafts for every write (no direct
writes; confirmation executes the same service function with the user's own context), per-department toolsets
(property, community, essential_services, household, concierge, billing) wrapping the services built in Steps 4–9.
Step 11: orchestrator (`app/orchestrator/`): agent registry, intent router, dispatcher, conversation context,
response builder, approval/draft manager; providers `anthropic` (behind the provider interface), `offline`
(deterministic rules) and `scripted` (tests); `/ai` routes; tests for scoping, draft confirmation and refusal paths.
