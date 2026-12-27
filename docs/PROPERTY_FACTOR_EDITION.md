# Property Factor Edition (Scotland)

Branch `scottish-factor`. This edition runs the platform for a **property factor**: a company that manages the common parts
of developments and tenement blocks for the homeowners, under the title deeds, the Property Factors (Scotland) Act 2011 and
the Code of Conduct for Property Factors.

Branding is neutral (`Demo Property Factors`) and set under company settings. All demo data is synthetic.

> The compliance rules built in here follow the Code of Conduct as the platform's authors read it. They are not legal
> advice. The factor's compliance lead should check the statement, the debt recovery steps and the complaint timescales
> before going live.

## Who uses it

| Shell | Role key | Who |
|---|---|---|
| Owner | `owner` (shown as **Factor director**) | Directors. See every development, the AI decision log and the limits |
| Manager | `facility_manager` (shown as **Property manager**) | Runs developments: repairs, contractors, quotes, insurance, complaints, approvals |
| Manager | `finance_officer` | Fees, contractor invoices and payments, funds, budgets, arrears |
| Contractor | `contractor` | Contractor firms. They quote, do the jobs they were given, and invoice. They see only their own firm's work |
| Resident | `unit_owner`, `tenant` (shown as **Homeowner**) | Report repairs, see their account, their deed shares, the statement, insurance and complaints |

Contractor logins are tied to a firm (`StaffProfile.vendor_id`). The firm must be **approved** with **in-date insurance**
before any agent instructs it.

## The six agents

The coordinator sends each question to the right agent. In chat, agents read through scoped tools and anything that
changes records is a **draft** the person confirms. Away from chat, agents take **decisions** (below).

| Agent | Looks after | Decisions it takes |
|---|---|---|
| Maintenance & Repairs | Roofs, gutters, closes, lighting, door entry, gardens, cleaning; homeowner repair reports | `repair.triage`: who is responsible under the title deeds, priority, response target; owner's own repairs explained with the deed clause |
| Contractors | Appointing, quotes, instructing, sign-off, performance | `repair.route` (instruct or ask for quotes), `quote.award` (best value: 60% price, 40% past performance), `work.signoff` (notes, after photo, cost check, review) |
| Finance | Factoring fees, contractor invoices, funds, budgets, arrears | `invoice.approval` (within tolerance of the instructed price, then recharge by deed shares), `arrears.step` (the statement's debt recovery steps, at least 7 days apart) |
| Insurance | Buildings insurance, renewals, claims | `insurance.triage` (opens a likely claim from a repair report), `insurance.renewal` (60 days ahead; flags a revaluation when the valuation is over 3 years old) |
| Homeowner Communication | Enquiries, updates, complaints | `complaint.intake` (category, stage, acknowledgement and the points the reply must cover) |
| Compliance | Code of Conduct, records, the statement | Runs the compliance check on every other agent's decision; can block one |

## How a decision is taken

```
event (repair reported, quote received, job completed, invoice received, complaint raised, daily check)
  -> agent builds a Proposal  (model when available, rules otherwise; both give their reasons)
  -> Compliance check against the Written Statement and the Code
       blocked             -> logged, a person is told
       needs a person      -> awaiting approval (Approvals inbox, AI decisions page)
       ok                  -> applied, logged
```

* **Limits come from the factor's own Written Statement of Services**: delegated authority (default £500), emergency limit,
  quotes above a threshold, homeowner consultation above a threshold. Change them by publishing a new statement version.
* **No statement, no decisions.** Until a statement is published the agents only advise.
* **The model cannot blame the homeowner.** It may only say a repair is the homeowner's own when a deed clause says so;
  otherwise the answer is "unclear" and a person decides. Low confidence also goes to a person.
* **Disputed charges stop debt recovery** for that flat, and a **legal referral** always needs a person (Code section 4).
* Every decision stores its reasons, the rules applied, the compliance findings (with Code section), the source (model or
  rules) and who approved, rejected or overrode it. Staff can override any applied decision with a reason.

Who approves what: an award needs `manage_quotes`, an invoice `approve_contractor_invoice`, an instruction above the limit
`approve_work_order`, anything else `override_ai_decision`.

## Data model (migration `0003_property_factoring_scottish_edition`)

| Table | What |
|---|---|
| `service_statements` | Written Statement of Services, versioned: fee, limits, response targets, complaint stages, debt recovery steps, insurance summary |
| `cost_groups`, `cost_group_shares` | Who pays for what: each group (whole development, a block's close) with each flat's share from the title deeds, adding up to 1 |
| `deed_responsibilities` | Items (roof, gutters, windows...) with keywords, communal or homeowner, the cost group and the deed clause |
| `maintenance_funds`, `fund_movements` | Float and sinking funds with every movement |
| `budgets`, `budget_lines` | Yearly budget with an explanation per line; spent is calculated from paid invoices |
| `quote_requests`, `contractor_quotes` | Tenders, invited firms, quotes, award |
| `contractor_invoices` | Invoice against an instructed job; approve, hold, pay; recharge to owners by shares |
| `insurance_policies`, `insurance_claims` | Policies with valuation date; claims with status history |
| `complaints` | Two-stage procedure with due dates and the Tribunal pointer |
| `arrears_actions` | Each debt recovery step taken |
| `ai_decisions` | The decision log |

Vendors gained `is_approved` and `insurance_expiry`. Charge types `management_fee`, `common_repairs` and
`buildings_insurance` are seeded.

## API (under `/api/v1`)

* Development: `GET /projects/{id}/development`, `GET/POST /service-statements`
* Title deeds: `POST /cost-groups`, `PUT /cost-groups/{id}/shares`, `POST /deed-responsibilities`, `DELETE /deed-responsibilities/{id}`
* Funds and budgets: `POST /funds`, `GET/POST /funds/{id}/movements`, `POST /budgets`, `POST /budgets/{id}/status`
* Contractors and quotes: `GET /contractors`, `GET/POST /quote-requests`, `POST /quote-requests/{id}/quotes`, `POST /quote-requests/{id}/award`
* Invoices: `GET/POST /contractor-invoices`, `POST /contractor-invoices/{id}/approve`, `POST /contractor-invoices/{id}/pay`
* Insurance: `POST /insurance/policies`, `POST /insurance/policies/{id}/renew`, `GET/POST /insurance/claims`, `POST /insurance/claims/{id}/move`
* Complaints: `GET/POST /complaints`, `POST /complaints/{id}/respond`, `POST /complaints/{id}/escalate`
* Arrears: `GET /arrears`
* AI decisions: `GET /ai-decisions`, `GET /ai-decisions/summary`, `GET /ai-decisions/{id}`, `POST /ai-decisions/{id}/override`,
  `POST /ai-decisions/run/{arrears|renewals|quote_deadlines}`

Daily jobs: `factor.arrears` 07:00, `factor.insurance_renewals` 07:10, `factor.quote_deadlines` 07:20 (Europe/London).

## Screens

* **Manager:** Dashboard, Repairs, Jobs, Quotes & contractors, Finance (invoices, funds, budgets, arrears), Fee collection,
  Insurance, Complaints, Development & deeds (statement, responsibilities, cost groups and shares), AI decisions, Approvals,
  AI Command Center.
* **Factor director:** Dashboard, AI decisions, Development.
* **Homeowner:** Home, Repairs, Development (statement, who is responsible for what, their shares, funds, budget,
  insurance), Account, Insurance (report an incident), Complaints, AI assistant.
* **Contractor:** Quotations, My jobs, Invoices.

## Demo data — "Demo Gardens", Glasgow

```bash
cd backend && DEMO_MODE=true python -m app.seed.factor_demo
```

Two blocks, 12 flats, 7 contractor firms (one unapproved with expired insurance), deed responsibilities, a published
statement, two funds, an approved budget, a policy renewing in 45 days, four months of fees with three flats behind, six
homeowner repair reports the agents triage (one instructed and invoiced, one over the limit waiting for approval, one the
owner's own, one opening an insurance claim), a roof tender above the consultation threshold, and a complaint.

Password for every login: `DemoFactor#2026` (or `DEMO_PASSWORD`).

| Role | Email |
|---|---|
| Factor director | `director@example.com` |
| Property manager | `manager@example.com` |
| Finance officer | `finance@example.com` |
| Homeowner (B1-0/1) | `homeowner@example.com` |
| Contractor (electrical) | `clyde@example.com` |
| Contractor (roofing) | `roofwise@example.com` |
| Super admin | `admin@example.com` |

## What is not built

* Real bank feeds, direct debit and payments to contractors (payments are recorded; money moves outside the platform).
* Formal homeowner votes (consultation is a status and a notice, not a ballot).
* The Tribunal application itself (homeowners are told when and where they can apply).
* The residential modules (community, concierge, household, essential services) are hidden from navigation in this
  edition; their code and tests remain.
