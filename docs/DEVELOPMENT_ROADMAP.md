# Development Roadmap

Phases follow section 17 of the master build prompt. Each phase ends with its tests passing before the next starts.
**Agent build order decision:** department agents are built **after all pillars** (Step 10), in pillar order
Property → Community → Essential Services → Household → Concierge, on one shared tool framework. Rationale: the tool
framework, action registry and orchestrator are designed once against complete domain services, so every agent uses
the same confirmation path as the UI.

| Phase | Scope | Exit criteria |
|---|---|---|
| 1. Inspect | Repository/environment inspection | Findings in `IMPLEMENTATION_LOG.md` |
| 2. Architecture | Docs in `docs/` | Reviewed docs committed |
| 3. Foundation | Backend skeleton, config, DB, Alembic, auth, RBAC + scoped assignments, Scope Resolver, company setup, projects/towers/units, occupancy, audit, notifications, attachments, idempotency, approvals engine | Scope-isolation + auth tests green |
| 4. Billing | Charge rules, cycles, idempotent invoices, append-only ledger, mock gateway, webhooks, receipts, waivers (approval), late fees, opening balances | Billing tests green |
| 5. Property | Requests, work orders, SLA + escalation, DLP defects, assets, PM generation, AMC, inspections, meters, technician endpoints, reports | Lifecycle tests green |
| 6. Community | Amenities/bookings (exclusion constraint), passes + gate + walk-in approval, notices, polls, events, incidents, emergency contacts, directory | Concurrency + gate tests green |
| 7. Essential services | Catalog, providers, slots, orders, subscriptions + idempotent generation, pause/skip/vacation, cut-offs, day sheet, proofs, billing | Generation/cut-off tests green |
| 8. Household | Profile + delegation, domestic staff + gate passes + attendance, vehicles, pets, appliances, reminders, vault | Access-control tests green |
| 9. Concierge | Types, requests, quotes + approval binding, partners, fulfilment, billing after confirmation | Quote tests green |
| 10. Agents | Tool framework, 5 agents + billing toolset | Per-agent tests green |
| 11. Orchestrator | Registry, router, dispatcher, context, consolidation, drafts/approvals, conversations, limits | AI suite green |
| 12. Frontend | Owner, Manager, Resident, Staff shells, AI Command Center, dashboards, reports, settings | Build + e2e smoke green |
| 13. Validation | Full suites, migrations up/down, docker compose from clean clone, docs | Definition of Done checklist |

## Future (out of scope for this release)
Native apps, IoT/access-control device adapters, real payment gateway adapters (Razorpay/Stripe), SMS/WhatsApp
providers, Leasing/Sales agents, GL accounting export, multi-language UI strings beyond English.
