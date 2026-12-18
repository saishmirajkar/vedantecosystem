# Vedant Developers and Builders — Residential Operations Platform

> **Vedant edition** (branch `vedant-developers`). This branch is the platform on `main`, branded for Vedant Developers
> and Builders, with one change to how repairs are run:
> * There are no **helpdesk**, **vendor** or **technician** logins. The facility manager triages requests and gives each
>   job to a named member of the **in-house team**, the in-house team as a whole, or a vendor firm. None of them signs
>   in: the manager records the visit time, start and completion (`Work orders` and the request view: *Set visit*,
>   *Work started*, *Work finished*).
> * The manager adds in-house staff by name (phone and skills optional) and vendor firms on **Manager → Team &
>   vendors**, edits them, and deactivates them when they leave. Everyone listed there appears in the *Assign* list
>   with their open job count. A name can be on the list only once.
> * The manager adds residents on **Manager → Residents**: every flat with its owners, tenant and family, and who
>   has not signed up yet. Open a flat to add an owner, a tenant (the owner approves on their app) or a family member,
>   end an ownership or tenancy, or remove someone. Each person added with a mobile number or email gets a sign-in
>   link the manager copies or sends on WhatsApp; it opens a *Set your password* page, and the resident then signs in
>   with that number or email. *New sign-in link* replaces a lost or expired one. A 10-digit number is read as Indian
>   (`DEFAULT_PHONE_PREFIX`, default `+91`), so residents can sign in with or without `+91`.
> * When the manager adds a tenant to a flat that has an owner, the owner decides on their **Home** page: a *Waiting
>   for your approval* card shows the tenant, lease start and who asked, with *Approve* / *Reject* and an optional
>   note. Approving activates the tenant (who gets a *Welcome* notification and can sign in to the flat); rejecting
>   tells the manager, with the note. Notifications open the matching page in each workspace (an approval opens Home
>   for residents and *Approvals* for staff).
> * Residents give a guest a **several-day visitor pass** (Community → Visitors → *Several days*): first and last day
>   (up to 30 days) and the hours each day, e.g. 20–23 Dec, 10:00–22:00. The guest uses the same code or QR every day
>   and can come in any number of times within those hours; the gate sees *Several-day pass · day 2 of 4 · 10:00–22:00
>   daily · entered 3 times before* and the server refuses the code outside the hours (the guard can still use the
>   walk-in flow, which asks the resident). The resident's list shows the dates, hours and how many times the pass was
>   used, and they can revoke it at any time. One-day passes work as before.
> * Residents and tenants follow every request step by step: received, accepted, assigned (the in-house team or the
>   vendor firm; a staff member by first name only), visit time, work started, fixed, confirmed, with a plain history. Costs, internal notes
>   and staff contact details are never shown to them. They are notified at each step.
> * Overdue requests escalate to the facility managers first, then to the developer owner.
> * Upgrading an existing installation: `alembic upgrade head` (migrations `0003` to `0006`) switches off existing
>   helpdesk, vendor and technician grants (kept as history), creates the in-house team, and turns every former
>   technician into a named in-house staff member (same name, phone and skills) who keeps their open jobs and
>   maintenance schedules. `0006` adds the daily hours of several-day visitor passes.
>
> The demo data stays synthetic ("Demo Residency"); only the company name is Vedant's.

A white-label platform for running residential communities after handover. It serves the **Owner** (the developer), the
**Manager** (facility team) and the **Resident** (owners and tenants), plus gate staff, the concierge desk and a super
admin. Maintenance work is done by the in-house team or vendor firms, recorded by the manager.

| Area | What it covers |
|---|---|
| Platform core | Companies, projects, towers and units; occupancy (owners, tenants, household members); roles and scopes; approvals; audit log; notifications; private file storage |
| Resident billing | Charge heads, billing cycles, invoices, late fees, receipts, offline payments, sandbox online payments, collections |
| Property | Service requests with SLAs, work orders (in-house team or vendors), assets, preventive maintenance, AMC contracts |
| Household | Domestic staff, vehicles, pets, household reminders |
| Lifestyle concierge | Concierge requests, desk quotes, resident approval, fulfilment |
| Essential services | Providers, catalog, time slots, one-off orders, subscriptions (milk, laundry and similar) |
| Community | Notices, polls, events, amenity bookings, incidents, visitor passes, gate log, deliveries |
| AI Command Center | One AI agent per pillar behind an orchestrator. Agents read only through scoped tools and propose drafts; nothing that costs money or changes records happens until a person confirms it |

The architecture, data model, permissions and security notes are in [`docs/`](docs). Build progress, assumptions and test
results are in [`IMPLEMENTATION_LOG.md`](IMPLEMENTATION_LOG.md).

**Not included:** CRM, construction management, a full general ledger, a public marketplace, native mobile apps and real
IoT. Payments run in **sandbox mode only**: no real money moves.

## Stack

- **Backend:** Python 3.12+, FastAPI, SQLAlchemy 2, Pydantic 2, Alembic, PostgreSQL, Redis, Celery (worker + beat), S3 / MinIO
- **Frontend:** React 19, TypeScript (strict), Vite, Tailwind CSS 4, React Router, TanStack Query, Recharts
- **AI:** Anthropic API behind a provider layer, with a deterministic offline provider when no API key is set
- **Ops:** Docker Compose (Postgres, Redis, MinIO, API, worker, beat, nginx-served web app)

## Run with Docker (recommended)

```bash
cp .env.example .env
```

Edit `.env`: at minimum set `SECRET_KEY`, `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` and `PAYMENT_WEBHOOK_SECRET`. Then:

```bash
docker compose up -d --build
```

```bash
docker compose --profile seed run --rm seed
```

The second command loads the optional demo data, described below. It needs `DEMO_MODE=true` and an empty database.

| URL | What |
|---|---|
| http://localhost:8080 | Web app (nginx also proxies `/api` to the backend) |
| http://localhost:8080/api/docs | Interactive API docs |
| http://localhost:9001 | MinIO console (log in with `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD`) |

The API runs database migrations and creates its private storage bucket on start. Uploaded files are served only through
short-lived signed URLs; the browser reaches MinIO at `S3_PUBLIC_ENDPOINT_URL` (default `http://localhost:9000`).

Note: upstream `minio/minio` images are no longer published on Docker Hub, so the compose file pins a community build of
MinIO (`pgsty/minio`). Any S3-compatible store works: point `S3_ENDPOINT_URL` at it.

## Run locally (without Docker)

Needs Python 3.12+, Node 22+, PostgreSQL 16 and Redis 7.

**Backend**

```bash
cd backend
```

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
```

```bash
cp ../.env.example .env
```

In `backend/.env`, set `DATABASE_URL` and `REDIS_URL` for your machine, and `CORS_ORIGINS=http://localhost:5173`. Then:

```bash
alembic upgrade head
```

```bash
uvicorn app.main:app --reload --port 8000
```

**Background jobs** (SLA escalation, late fees, pass expiry, reminders and the rest), each in its own terminal from `backend/`:

```bash
celery -A app.workers.celery_app worker --loglevel=INFO
```

```bash
celery -A app.workers.celery_app beat --loglevel=INFO
```

Without Celery, the same jobs can be listed and run by hand:

```bash
python -m app.workers.jobs list
```

```bash
python -m app.workers.jobs run all
```

**Frontend**

```bash
cd frontend && npm install && npm run dev
```

Open http://localhost:5173. Vite proxies `/api` to `http://localhost:8000`; set `VITE_API_PROXY` to change that.

## Demo data — "Demo Residency"

With `DEMO_MODE=true`, the seed builds a synthetic community on an empty database:

- 3 towers (A, B, C), 240 units, about 200 occupied, with owners and tenants
- 6 months of billing history with payments, and the demo resident overdue for last month
- Service requests at every lifecycle stage, assets with PM schedules and an AMC
- Amenity bookings, notices, a poll, events, incidents, visitor passes and deliveries
- Service providers, subscriptions and orders; household staff and vehicles; concierge requests

```bash
cd backend && DEMO_MODE=true python -m app.seed.demo
```

Docker: `docker compose --profile seed run --rm seed`

Every page shows a **DEMO DATA** badge while `DEMO_MODE=true`, and a **PAYMENTS SANDBOX** badge because payments are mock
only. All people, emails and numbers are synthetic. The seed goes through the real API, so the same permission checks, fee
checks and audit logging apply. It refuses to run if the database already has a company.

### Demo logins

Every account uses the password **`DemoResidency#2026`**, unless you set `DEMO_PASSWORD` (at least 10 characters) before
seeding.

| Role | Email | Lands on |
|---|---|---|
| Owner (developer) | `owner@example.com` | Portfolio dashboard |
| Manager | `manager@example.com` | Operations dashboard |
| Resident (owner of A-0101) | `resident@example.com` | Resident home |
| Tenant (of A-0101) | `tenant@example.com` | Resident home |
| Gate | `gate@example.com` | Gate verification |
| Concierge desk | `desk@example.com` | Concierge queue |
| Super admin | `admin@example.com` | Owner shell |

The login page also supports one-time codes by phone: `+910000000101` (resident) or `+910000000202` (tenant). SMS is a
mock adapter, so outside production the code is printed in the API log (`docker compose logs api`).

Never use demo credentials outside a local demo. With `ENVIRONMENT=production` the API refuses to start with
`DEMO_MODE=true` or with the development secrets.

## Payments (sandbox)

Online payments use a mock provider. "Pay now" opens a sandbox checkout page (`/pay/mock/<order>`) where you choose
success or failure. The result comes back through the same signed webhook path a real gateway would use, so receipts,
invoice status and the audit log update exactly as they would in production. Card, bank and government ID numbers are
never stored.

## AI

- `AI_PROVIDER=auto` (the default) uses Anthropic when `ANTHROPIC_API_KEY` is set and the offline provider otherwise.
- The **offline provider** is deterministic: it routes questions by keyword, runs the same scoped read tools and builds the
  same drafts. The whole app, including the AI Command Center, works without a key.
- Agents never write SQL and never act directly. A cost-bearing or record-changing action becomes a **draft** that the user
  confirms, edits or cancels. Drafts expire after `AI_DRAFT_TTL_MINUTES`.
- The API key stays on the server. The frontend never sees it.

## Tests

```bash
cd backend && . .venv/bin/activate && pytest && ruff check app tests
```

The backend tests need a reachable PostgreSQL; Redis is optional. Tests that call the real Anthropic API are marked
`live_llm` and skipped by default (`pytest -m live_llm` runs them when a key is set).

```bash
cd frontend && npm run build && npm test
```

## Configuration

All settings come from environment variables; [`.env.example`](.env.example) lists them with placeholders. Never commit a
real `.env`.

| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | `development`, `test`, `demo` or `production` (production refuses the development secrets and demo mode) |
| `DEMO_MODE` | Shows the DEMO DATA badge and allows the demo seed |
| `SECRET_KEY` | Signs tokens and local file links (at least 32 random characters) |
| `DATABASE_URL`, `REDIS_URL` | PostgreSQL and Redis connections |
| `STORAGE_BACKEND` | `local` or `s3`, plus the `S3_*` settings |
| `PAYMENT_WEBHOOK_SECRET` | Verifies sandbox payment webhooks |
| `ANTHROPIC_API_KEY`, `AI_PROVIDER` | AI provider selection |
| `CORS_ORIGINS` | Comma-separated origins allowed to call the API directly |
