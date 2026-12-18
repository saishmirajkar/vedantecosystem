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
* AI: tools take no unit or project argument. The active unit/project comes from the chat request (UI selector),
  validated by the context manager against the user's grants; a user with a single unit gets it automatically.
  Record references the model passes (request/order numbers, ids) are resolved and then loaded through the domain
  service, which applies scope (out of scope = "not found or not accessible").
* AI: DRAFT tools run the action's `prepare` step (domain schema validation, scope check, fee/total preview) and
  store an `action_drafts` row bound to the SHA-256 of the canonical parameters. Fees and totals shown on the draft
  are written into the parameters (`expected_fee` / `expected_total` / quote `params_hash`), so a price change
  between draft and confirmation fails the draft with `fee_mismatch` instead of charging a different amount.
  Edited parameters on confirm always create a new draft. Failed/expired outcomes are returned (not raised) so the
  draft's state is committed.
* AI: secrets never reach the model or the stored conversation: visitor pass codes/tokens, staff gate codes,
  checkout URLs and quote hashes are returned only in the confirm response to the user's client. Phone numbers and
  emails are masked in all tool output; lists sent to the model are capped at 25 rows.
* AI: the offline provider answers with READ tools chosen by keywords (or each agent's defaults) and never prepares
  drafts from free text; it says so and points to the in-app form.
* AI: the router uses a low-effort structured-output call when a model is configured and falls back to keyword rules
  (including "briefing" → all available agents, and follow-ups → the previous turn's agents) on any error.
* AI: agents run sequentially, each in its own savepoint; a failing agent yields a "department unavailable" section
  and an overall `partial` status. The per-agent timeout is enforced through the API client timeout plus a deadline
  check between loop iterations.
* AI: technicians, security and desk roles do not hold `access_ai_command_center` by default (role catalogue), so
  the Command Center is for owners, managers, helpdesk and residents unless a role is edited.
* Frontend: no UI kit dependency. shadcn-style means small components kept in the repo (`src/components/ui.tsx`,
  Tailwind 4 classes, native `<dialog>` for modals) instead of Radix, to keep dependencies minimal. Runtime
  dependencies: React, React Router, TanStack Query, Recharts, qrcode, lucide-react, clsx. TypeScript 7 (strict,
  `noUncheckedIndexedAccess`).
* Frontend: the access token lives only in memory; the refresh token is the HttpOnly `above_refresh` cookie, and the
  app restores a session with `POST /auth/refresh` (sent with `X-Requested-With`). No secrets or provider keys exist
  in the frontend; the API is reached through `/api` (Vite proxy in dev, nginx in Docker).
* Frontend: the shell is chosen from `/auth/me` `shells` (owner, manager, resident, technician, gate, desk; vendor
  roles use the desk shell). Users with several shells, units or projects get switchers; the choice is kept in
  localStorage. Navigation entries are hidden when the user lacks the permission; the API still enforces every rule.
* Frontend: totals shown before a purchase (service orders, subscriptions, amenity fees, event RSVPs, fixed-price
  concierge, quote acceptance) are sent back as `expected_*`, so the server refuses a charge that differs from what
  the user saw. Order totals mirror the server's rounding (`src/lib/pricing.ts`, unit-tested).
* Frontend: visitor pass codes and QR tokens are shown once, right after creation (the list endpoint never returns
  them). The sandbox checkout page (`/pay/mock/:orderId`) completes payments through the same signed webhook path as
  a real gateway.
* Jobs: every periodic job is a plain function in `app/workers/jobs.py` (`JOBS` registry, own transaction per run,
  idempotent). Celery beat builds its schedule from that registry, and `python -m app.workers.jobs run <name>|all`
  runs the same code without Celery. Daily jobs run at fixed UTC times; jobs that need a project's local date (late
  fees) loop over active projects.
* Demo seed: `python -m app.seed.demo` drives the real API in-process (TestClient on one DB session, a savepoint per
  request) so permissions, fee checks, approvals and audit apply exactly as in production. It runs in one
  transaction, refuses a database that already has a company, and history is backdated only through timestamps.
* Docker: upstream `minio/minio` and `minio/mc` images are no longer published on Docker Hub, so compose pins the
  community build `pgsty/minio`. The API creates its private bucket on start (`python -m app.integrations.storage`)
  instead of relying on an `mc` init container. Signed download URLs use `S3_PUBLIC_ENDPOINT_URL` (browser-reachable)
  while the API talks to `S3_ENDPOINT_URL` on the Docker network. SSE-S3 headers are configurable
  (`S3_SERVER_SIDE_ENCRYPTION`) because MinIO without a KMS rejects them; compose leaves them off.
* `ENVIRONMENT=production` refuses to start with the development `SECRET_KEY` / `PAYMENT_WEBHOOK_SECRET`, any value
  containing `change-me`, or `DEMO_MODE=true`.
* Mock SMS / WhatsApp adapters log the message body outside production so one-time login codes are usable in a demo.
* Reports: `GET /reports/portfolio` (per-project KPIs, totals, 6-month collections trend; needs
  `view_portfolio_analytics` or `view_reports`, scoped) and `GET /reports/operations` (requests by status, category
  and day; work orders by status). Values are labelled `calculated`. Occupied units are those with status
  `owner_occupied` or `tenanted`.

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

* Step 10 — AI tool framework (`backend/app/ai_tools/`): `AITool` (READ/DRAFT, permission, Pydantic input model,
  handler), `ToolContext` with trusted unit/project selection, `ToolResult` with labels and typed cards
  (table/record/metric/draft), `run_tool` (validate → permission → handler in a savepoint → redact → execution log),
  strict JSON schemas (closed objects, unsupported constraints stripped and enforced by Pydantic), action registry
  (`prepare` + `execute` per action type). Toolsets: property (14 tools), community (16), essential services (11),
  household (10), concierge (7), billing (5) — 63 tools, 20 draft action types, all wrapping the Step 4–9 services.

* Step 11 — agents and orchestrator: `BaseAgent` (shared rules prompt, manual tool loop with iteration/tool-call/
  timeout limits, refusal and max-token handling, offline planner) and six department agents (billing as a core
  toolset); `orchestrator/`: providers (`AnthropicProvider` with adaptive thinking, effort, strict tools, server-side
  refusal fallbacks; `OfflineProvider`; `ScriptedProvider`), agent registry with DB sync, intent router
  (structured output + keyword fallback), context manager (ownership, unit/project validation, plain-text history),
  dispatcher (isolated failures, run logs), response builder, approval manager (confirm/edit/cancel/expire,
  idempotent replay, permission re-check, completion message in the conversation), main pipeline and `/ai` routes
  (chat, conversations, agents, drafts, suggestions). The agent registry is synced at first-run setup.

* Step 12 — frontend (`frontend/`): login (password and phone code), six role shells with header badges (DEMO DATA,
  PAYMENTS SANDBOX), notifications, shell/unit/project switchers, desktop sidebar and mobile bottom navigation.
  Resident: home (dues, requests, notices, gate approvals), service requests (create with category suggestion,
  comments, confirm or reopen), community (notices, events/RSVP, polls, amenity availability and booking, visitor
  passes with QR, incidents), essential services (catalog, slots, orders, subscriptions with skip/pause/resume),
  household (domestic staff with gate code, reminders, members), concierge (dynamic request forms, quotes), dues
  (online payment via sandbox link, invoices, payments, ledger). Manager: operations dashboard (Recharts),
  request triage with SLA and technician suggestions, work orders, community admin, delivery day sheet, concierge
  queue (quote, start, fulfil), collections (ageing, offline payments), approvals. Owner: portfolio dashboard.
  Technician jobs (visit code, start, pause, complete). Gate console (verify, walk-in approval, inside now, expected
  today, entry log). AI Command Center page plus a floating launcher on every shell: conversations, department
  status, suggestions, cards rendered by label, draft Confirm / Edit / Cancel.
* Reports module (`backend/app/modules/reports/`) for the owner and manager dashboards.
* Step 13 — operations and delivery: job registry + Celery app and beat (18 jobs), demo seed "Demo Residency"
  (3 towers, 240 units, ~200 occupied, 6 months of billing, requests, community, services, household, concierge;
  logins for owner, manager, resident, tenant, technician, gate, desk, helpdesk, admin), Dockerfiles (API image;
  web image = Vite build served by nginx with `/api` proxy and SPA fallback), `docker-compose.yml` (postgres, redis,
  minio, api, worker, beat, web, optional `seed` profile), root `.env.example` (placeholders only), README.
  UX fixes from the browser pass: order modal preselects and requires a slot for visit items; modals confirm success
  with a flash notice; charts no longer render mid-animation; overdue dues say "Overdue since"; assistant messages
  render safe minimal markdown (`RichText`, React nodes only); dates outside the current year show the year.
* UI refresh — signal board (2026-12-13): the owner Portfolio, manager Dashboard and resident Home now use a
  "signal board" layout adapted from a supplied design (soft canvas, mesh-gradient cards, grain, pill tabs).
  The design's dot-matrix numbers are replaced by Instrument Serif figures that rise in, per the request to make
  the figures feel less like a tech site. Components live in `frontend/src/components/ui/signal-matrix-board.tsx`
  and are fed only by `/reports/portfolio`, `/reports/operations` and the resident's own lists: nothing on the
  board is invented. `frontend/src/features/dashboard/OperationsBoard.tsx` serves owner and manager (Overview,
  Collections, Operations tabs); links appear only where a page exists for that role.
  Setup changes: `components/ui.tsx` moved to `components/ui/index.tsx` (imports unchanged), shadcn-style
  `components.json`, `cn()` in `lib/utils.ts`, font tokens `font-display` / `font-label` / `font-figure` in
  `index.css`. New dependencies: framer-motion, tailwind-merge, @fontsource/{figtree, hanken-grotesk,
  instrument-serif} (self-hosted fonts; lucide-react and clsx were already present).
  The design's background videos and images from a third-party CDN are not used: the host is unreachable here and
  hotlinking would send residents' IP addresses to a third party. `VideoBed` accepts self-hosted clips instead.
  Motion respects `prefers-reduced-motion`; figures keep an sr-only full value.
* Site-wide theme (2026-12-13): every page now uses the signal theme, not only the dashboards.
  `index.css` re-points the colour tokens (warm neutrals for `slate-*`, ink for `brand`, softened status colours,
  `canvas` / `card` / `cell` / `ink` / `acid` utilities), sets Figtree as the body font and Hanken Grotesk for
  headings; fonts are imported once in `main.tsx`. The shared kit (`components/ui/index.tsx`) was restyled with the
  same props: pill buttons and tabs, soft rounded cards, inputs with an acid focus ring, large page titles, serif
  figures in `Stat`, lighter tables and dialogs. It now merges classes with `cn()` (tailwind-merge), so a page's
  width or colour override wins over the kit default (the request search box was full width because of this).
  The app frame (header, pill side menu, floating phone tab bar), sign-in page (gradient panel + form), AI launcher,
  chat, Command Center, AI cards and charts follow the theme; gate and visitor codes use serif figures.
  Theme values live in `components/ui/signal-theme.ts`, so sign-in does not load the board's animation code
  (main chunk 379 kB, was 343 kB before the theme; the rest is tailwind-merge).
  Fixes found on the way: the floating assistant button covered the Send button on the Command Center page (it is
  now hidden there); the concierge queue showed raw browser dates instead of the shared format; on phones the
  header badges fold into the subtitle line and table identifiers no longer break across lines.

* **Vedant Developers and Builders edition (2026-12-15, branch `vedant-developers`).** `main` keeps the general
  build; this branch is the same product configured for Vedant Developers and Builders.
  * Roles: no Helpdesk Executive and no Vendor roles (`RETIRED_ROLES` in `rbac_defaults.py`). Migration `0003`
    switches off existing grants of them (`is_active = false`, `ends_at` set), deletes the role if nothing was ever
    granted, otherwise renames it "(retired)" with no permissions. Creating a user with either role is refused (422).
  * Escalation is two levels: facility managers (holders of `manage_tickets`), then the owner side (holders of
    `approve_high_value_work`, company scope included). Default `escalation_minutes` is `[0, 1440]`; migration
    `0003` rewrites projects still on the old default `[0, 240, 1440]`.
  * Vendors have no login. The manager assigns a work order to a technician or a vendor firm (one list) and records
    the vendor's steps: set/change visit, vendor started, vendor finished (notes, vendor's bill, optional photos).
    When the manager records for a vendor, the resident visit code and the after photo are not required (the
    event says "Recorded by the facility team for <vendor>"); in-house technicians still need both.
  * Resident / tenant tracker: `GET /service-requests/{id}` now returns `progress` (steps with times, who is
    attending — vendor name or the technician's first name — visit time, readable history). Costs, vendor ids and
    approvals stay hidden from residents. The raiser is notified when the job is assigned, a visit is booked and
    work starts. Booking a visit moves the request to "scheduled".
  * Manager screens: "What the resident sees" on the request detail (wider dialog), vendor name and visit time on
    Work orders. The resident's "Was this fixed?" card now sits under the tracker.
  * Branding: company name "Vedant Developers and Builders" (seed, page title, app manifest). Demo data stays
    synthetic; the seed adds three vendor firms and two showcase vendor jobs for the demo resident and tenant.
  * Also fixed (the bug exists on `main` too): technicians could not complete in-unit request jobs because the
    server requires an after photo and the app had no way to attach one. The completion dialog now uploads photos
    and blocks "Mark complete" until one is attached for in-unit jobs.
  * **No technician login (2026-12-16).** The built-in Technician role is retired too (`RETIRED_ROLES`). Every job
    goes to the **in-house maintenance team** (a `vendors` row with the new `is_in_house` flag, created at setup) or
    a vendor firm, and the manager records the visit, start and finish for both ("Work started" / "Work finished").
    Residents see "Facility team · In-house maintenance team". Migration `0004` adds the flag, creates the team on an
    installed system, moves active technician jobs and maintenance schedules to it, switches off technician grants
    and renames the AI catalogue entry. New `GET /projects/{id}/work-order-assignees` (team first, then vendors,
    with open job counts) feeds the manager's assign list; the AI tool `get_team_workload` replaces
    `get_technician_workload`, and the work-order drafts take a team or vendor id. The demo seed has no technician
    logins; preventive maintenance goes to the team (lifts to the lift AMC vendor). A client-defined field role
    with `update_work_order` still works and keeps the visit-code and after-photo checks; the jobs screen stays for
    that case only.
  * **Named in-house staff from the manager's dashboard (2026-12-17).** New manager page *Team & vendors*
    (`/m/team`, `manage_vendors`): add in-house staff by name (phone and skills optional, no login) and vendor
    firms, edit them, deactivate or reactivate them, with open job counts. `vendors.is_individual` marks a person;
    `is_in_house` stays true for both the team and its members. The assign list now offers the team ("anyone"),
    then each person, then vendor firms, with skills and open jobs. Residents see a staff member's first name only,
    never the phone. A name can be on the list only once (409, case and spaces ignored). Migration `0005` adds the
    column and turns each former technician into a named staff member (name, phone, skills from their staff
    profile) who keeps their active jobs and maintenance schedules; `0004` was changed to leave that move to `0005`
    (before, it moved the jobs to the team as a whole). The demo seed adds two named staff members.
    Fixed while testing: the Work orders *Assign* dropdown read the selected value after React had reset it, so the
    request went out empty (422) and nothing was assigned. The same bug exists on `main`.
  * **Residents page (2026-12-18).** Manager → *Residents* (`/m/residents`): flats with owners, tenant, people and
    sign-up status, search and filters (tower, vacant, no owner, not signed up). A flat opens a panel to add owners,
    tenants and family (with or without a login), end ownerships and tenancies, remove family, and make a new
    sign-in link. New links are shown to copy or send on WhatsApp, rebuilt on the address the page is served from.
    New public page `/accept-invite` (set password); before this the invite links the server sent led nowhere, on
    `main` too. Backend: `GET /projects/{id}/residents`, `POST /users/{id}/invite`, tenancies return an invite link,
    `login` status on occupancy rows, `HouseholdMember.user` relationship. Phone numbers are normalised when people
    are created and at sign-in (`normalize_phone`, `DEFAULT_PHONE_PREFIX=+91`): before, a number typed with spaces
    or without `+91` could not be used to sign in.
  * **Owners approve tenants on Home (2026-12-18).** A tenant added by the manager to an owned flat waits for the
    owner, but residents had no approvals page and the notification link (`/approvals/{id}`) led nowhere. The
    resident Home page now starts with a *Waiting for your approval* card (pending approvals whose
    `approver_user_id` is the signed-in user; tenant, lease start, requested by; Approve / Reject with an optional
    note and the `params_hash`). It refreshes only the approvals, notifications and the signed-in user afterwards.
    Notifications are now clickable in every workspace through `notificationTarget` (`src/lib/links.ts`): approvals
    go to Home for residents and to *Approvals* for managers and owners; tickets, work orders, jobs, billing,
    community, visitors, household, concierge and services links go to the matching page, and links a workspace
    has no page for stay plain. Server: `ApprovalOut.approver_user_id`; tenant approvals record `tenant_name` and
    `unit_number`; approval outcome notifications carry the link and the decision note. Also: an owner who no
    longer lives in the flat (it is rented out) no longer loads household data on Home or sees the Household menu
    entry (it returned 404 for them); the demo seed starts milk subscriptions on the first open day, so seeding
    after the 21:00 cut-off no longer fails.
  * **Several-day visitor passes (2026-12-19).** Passes were one day only. A resident now picks *One day* or *Several
    days* on Community → Visitors; several days takes a first and last day (up to 30) and daily hours. The resident
    approves by creating the pass; the gate checks the same code at every visit. Migration `0006` adds
    `visitor_passes.daily_start`/`daily_end` with a check constraint; `create_pass` stores the window from the first
    day's opening to the last day's closing in the project time zone and never makes it single-use; `_pass_problem`
    refuses the code outside the daily hours and before the first day, at verify and at entry (the entry check runs
    under the row lock as before). The gate shows *Several-day pass · day X of N · hours · entered K times before*;
    the resident's list and the gate's *Expected today* show the dates, hours and entry count; the share dialog says
    *any number of entries*. Frontend helpers in `src/features/visitors/passWindow.ts`. Manager approval of long
    passes was offered as an option and not built.

## Pending

Nothing from the build plan. See Next steps for hardening beyond the requested scope.

## Known bugs

* Resident visitor pass form: the default window is today 10:00–22:00. After 22:00 project time, submitting the
  defaults is rejected ("valid_until must be in the future") until the resident changes the end time. Minor UX
  issue, not changed in the UI refresh.

Fixed during the UI refresh:
* The old dashboards summed `collections_30d.collected` with `+` on values the API returns as strings, which
  concatenated them when there was more than one project. The board converts with `Number()`.

Fixed during Step 13:
* `CORS_ORIGINS` given as a comma-separated env value crashed startup (pydantic-settings JSON-decodes list fields
  first); the field is now `NoDecode` and accepts comma-separated or JSON (test added).
* The backend could not be installed as a package outside the dev venv (setuptools found both `app` and `alembic`);
  `pyproject.toml` now declares the build system and limits discovery to `app*`.
* Celery's redis transport needs `packaging`, which a clean image lacks; now a declared dependency.
* S3 uploads always sent `ServerSideEncryption=AES256`, which MinIO without a KMS rejects; now configurable.
* Local file storage checked containment with a string prefix (`var/storage2` would pass); now `Path.is_relative_to`.
* The seed treated an empty `DEMO_PASSWORD=` as a too-short password; empty now means the default.
* Mock SMS logged only the subject, so OTP login was unusable without a gateway.

Fixed during Step 12:
* Portfolio report counted occupied units with `status == "occupied"`, a value occupancy never sets; it now counts
  `owner_occupied` and `tenanted` (test extended).

Fixed during Step 3 testing:
* Residents without `view_units` could open but not list their own unit — listing now ORs in own units.
* Scope clause ignored tower grants on tables without `tower_id` and unit grants on the `units` table itself.
* Project settings accepted negative/invalid values — now constrained (ranges, HH:MM, weekdays, timezone,
  tenant permission ceiling ⊆ delegable permissions); model validation errors return 422.
* Unit-attached files fell back to project-level visibility for content permissions (neighbour leak) — fixed.
* Marking another user's notification read returned 204 — now 404.

## Test results

Vedant edition, several-day visitor passes (2026-12-19): `pytest` → **184 passed, 1 skipped** (new
`test_multi_day_passes.py`: daily hours checked on every day and in the project time zone, refused before the first
day and after the last; created with dates normalised to the daily hours and never single-use; validation of end
before start, one time only, missing dates, more than 30 days and a range already over; the gate lets the same code
in three times with the pass still active and `day_of`/`days` reported; refused at verify and at entry outside the
hours). `ruff` clean; `tsc`, build clean; `vitest` **21 passed** (new `passWindow.test.ts`: day count, form checks,
request body, labels). Browser on the demo data: the form refuses an end time before the start, a resident creates a
4-day pass (share dialog: *19 Dec – 22 Dec · 00:00–23:59 each day, any number of entries*), the gate verifies it
twice (*day 1 of 4 … first visit*, then *entered once before*) and logs both entries, the resident's list shows
*Entered 2 times*, and a pass whose hours exclude the current time is refused with the hours. Smoke, flows and Vedant
browser checks rerun: pass.

Vedant edition, owner approval on Home (2026-12-18): `pytest` → **179 passed, 1 skipped** (new: owner sees the
request addressed to them with the tenant's name, approves it, the tenant is active on the Residents list, signs in
to the flat and gets *Welcome to A-102*, the manager gets *Approved*; owner rejects with a note, the tenant
disappears from the list, the manager gets the note, a decided request cannot be approved, the flat can be offered
again). `ruff` clean; `tsc`, build clean; `vitest` **17 passed** (new `OwnerApprovals.test.tsx`: the card renders
only the named approver's pending requests and nothing when there are none, the summary line, the decision body,
and notification links per workspace; rendered with `react-dom/server`, no new dependencies). Browser on the demo
data, twice: manager adds an owner to a vacant flat, the owner sets a password, manager adds a tenant, the owner
opens the notification from another page and lands on Home with the card; approve → tenant Active on the
manager's Residents page, tenant signs in to the flat with the *Welcome* notification, the manager's *Approved*
notification opens Approvals; reject with a note → no tenant on the flat and the note reaches the manager. No HTTP
or page errors; smoke, flows, Vedant and Residents scripts still pass.

Vedant edition, Residents page (2026-12-18): `pytest` → **178 passed, 1 skipped** (new `test_residents_admin.py`:
owner added with a link signs in, tenant link and owner approval, new link replaces the old one and is refused once
a password is set or outside the manager's flats, family with and without login, list access, residents see no
sign-up status, a local number works with or without `+91`). `ruff` clean; `tsc`, build, `vitest` (11) clean.
Browser on the demo data: manager adds an owner to a vacant flat, copies the link, adds a family member, makes a
new link; the owner sets a password from it and signs in with the bare 10-digit number and sees the flat; tenant
added and waiting for the owner's approval; smoke and Vedant flows still pass.

Vedant edition, named in-house staff (2026-12-17): `pytest` → **171 passed, 1 skipped** (new: manager adds a named
staff member and assigns them, resident sees the first name only and no phone, a deactivated person leaves the
assign list, residents cannot add staff, duplicate names refused; a flaky "750 in the response" check now looks
for the cost values themselves). `ruff` clean; `tsc`, build, `vitest` (11) clean. Upgrade checked on a database
built from `main`'s demo seed: Tarun Technician (16 open jobs) and Esha Electrician (19) became named in-house
staff with their jobs, no maintenance schedule left on a person, no technician grant active. Fresh database
migrated and seeded. Browser: all pages, the six flows, vendor and in-house jobs, and the Team & vendors page
(add a person and a firm, duplicate refused, assign the person from Work orders).

Vedant edition, technician login removed (2026-12-16): `pytest` → **169 passed, 1 skipped** (new: in-house team job
recorded by the manager, assignee list access, client-defined field role keeps the visit code, technician role
refused, seed has no technician and no job without a team or vendor). `ruff` clean; `tsc`, build, `vitest` (11)
clean. Upgrade checked on the previous demo database: 27 active technician jobs and 10 maintenance schedules moved
to the in-house team, 2 grants switched off. Fresh database migrated and seeded. Browser: all pages for the staff
and resident roles, the six flows, vendor and in-house jobs recorded by the manager and followed by the resident,
technician sign-in refused.

Vedant edition (2026-12-15): `pytest` → **167 passed, 1 skipped** (new `test_vendor_flow.py`: retired roles,
manager-run vendor job followed by the resident, technician naming and visit code, neighbour isolation; escalation
test now checks the two levels). `ruff check app tests` clean. `tsc`, `npm run build` clean, `vitest` → **11
passed**. Fresh database: `alembic upgrade head` + seed OK. Upgrade path checked on the previous demo database
(helpdesk grant switched off, vendor role removed, escalation setting rewritten). Browser: all pages for six
roles; the six end-to-end flows; resident and tenant trackers; manager assigns a vendor, books the visit, records
started and finished, resident sees it resolved without the bill; technician starts with the resident's code and
cannot complete an in-unit job until a photo is attached.

Site-wide theme (2026-12-13): `tsc -b` clean, `npm run build` clean, `npx vitest run` → **11 passed**. Browser pass:
every page for six roles at desktop width plus sign-in and resident/manager pages on a phone viewport, no page
errors; end-to-end flows (request, visitor pass, service order, sandbox payment, gate verify, single-use refusal)
all pass.

UI refresh (2026-12-13):
* Frontend: `tsc -b` clean, `npm run build` clean, `npx vitest run` → **11 passed** (compact money and percent
  formatting added).
* Browser pass (throwaway Playwright scripts): every page for six roles renders without page errors; the board in
  owner (3 tabs), manager and resident shells at desktop and phone widths; the end-to-end flows (request, visitor
  pass, service order, sandbox payment, gate verify, single-use refusal) all pass.

Step 13 (2026-12-08):
* `cd backend && pytest` → **163 tests: 162 passed, 1 skipped, 0 failed** (jobs 3, demo seed 2, config 3 added).
  Same time-of-day skip as Step 12. `ruff` clean.
* Frontend: `npm run build` clean; `npx vitest run` → **8 passed** (RichText escaping and year formatting added).
* Full seed on an empty database: 65 s locally, 76 s in Docker (240 units, 897 payments, 47 service requests,
  11 bookings, 41 subscriptions, 13 orders, 7 concierge requests).
* Browser smoke (Playwright, scratch script, not committed) against the seed, both on Vite (:5173) and on the Docker
  nginx build (:8080): every page of all six shells loads with no API errors and no page errors; the AI Command
  Center renders cards for resident and manager (offline provider). The only console noise is the expected 401
  from `/auth/refresh` before login.
* Browser flows on both builds: resident raises a request; visitor pass shows a 6-digit code with QR once; service
  order placed with the confirmed total; sandbox payment completes through the webhook path; gate verifies the pass
  and logs entry; single-use pass is refused the second time.
* Docker Compose stack started for real: all services healthy; API migrates and creates the bucket; demo seed via
  `docker compose --profile seed run --rm seed`; login and OTP login through nginx; PNG upload stored in MinIO,
  signed URL (localhost:9000) returns identical bytes, unsigned GET 403; beat dispatched `gate.walkin_timeout` and
  the worker ran it. Built here with a sandbox-only CA added through a scratch Dockerfile variant because this
  environment intercepts TLS; the committed Dockerfiles are unchanged by that and need no CA on a normal network.

Step 12 (2026-12-08): `cd backend && pytest` → **155 tests: 154 passed, 1 skipped, 0 failed** (reports 2 added). The
skip is `test_late_resident_cancellation_keeps_fee_but_manager_cancel_refunds`, which skips itself when no same-day
amenity slot is left inside opening hours at the time the suite runs (evening runs). `ruff` clean.
Frontend: `npm run build` (tsc strict + vite) clean; `npx vitest run` → **6 passed** (pricing mirror, formatting,
list helper). The UI has not yet been exercised in a browser against seeded data; that happens with the Step 13 seed.

Steps 10–11 (2026-12-08): `cd backend && pytest` → **153 passed, 0 skipped** (AI 34 added: tool contract, routing
per pillar, briefing, permission/visibility, scripted draft → confirm → execute, idempotency, edited params, expiry,
owner-only, invalid input, unavailable tools, out-of-scope leakage, refusal, conversation isolation, prompt
injection, fee change, secret handling, registry sync, every READ tool for 8 roles, every draft action type).
`ruff` clean. The live Anthropic tests (`pytest -m live_llm`) were not run: no API key in this environment, so the
real API code path is exercised only through the scripted provider.

Step 9 (2026-12-08): `cd backend && pytest` → **119 passed, 0 skipped** (concierge 6 added). `ruff` clean.

Step 8 (2026-12-08): `cd backend && pytest` → **113 passed, 0 skipped** (household 10 added). `ruff` clean.

Step 7 (2026-12-08): `cd backend && pytest` → **103 passed, 0 skipped** (essential services 11 added). `ruff` clean.

Step 6 (2026-12-08): `cd backend && pytest` → **92 passed, 0 skipped** (community 21 added). `ruff check` clean.

Step 5 (2026-12-07): `cd backend && pytest` → **71 passed** (property 13 added). `ruff check` clean.

Step 4 (2026-12-07): `cd backend && pytest` → **58 passed** (billing 20 added). `ruff check` clean.

Step 3 (2026-12-07): `cd backend && pytest` → **38 passed** (auth 9, scope isolation 10, roles/occupancy 10,
attachments/notifications/privacy 9). `ruff check app tests` clean.

## Next steps

The requested build is complete. Suggested hardening beyond the brief:
* Run `pytest -m live_llm` with a real `ANTHROPIC_API_KEY` (not run here: no key in this environment) and review
  agent answers on the seeded data.
* Real payment gateway adapter behind `PAYMENT_PROVIDER` (the mock path already uses signed webhooks).
* Real SMS / WhatsApp / malware-scan adapters (interfaces exist: `notify_channels.get_channel`, `AttachmentScanner`).
* Structured JSON logging and metrics; TLS termination in front of nginx with `COOKIE_SECURE=true`.
* Committed end-to-end browser tests (the smoke and flow scripts used here were throwaway).
* Code-split Recharts further if bundle size matters on slow networks (charts chunk ~128 kB gzip).
