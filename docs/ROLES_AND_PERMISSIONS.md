# Roles, Permissions and Scope Matrix

Roles are **data**: the defaults below are seeded at install and can be edited per deployment (Settings → Roles).
Code checks **permissions**, never role names. The source of truth for the default matrix is
`backend/app/modules/platform_core/rbac_defaults.py`; this document mirrors it.

## 1. Scopes

A role is assigned to a user **with a scope** (`user_role_assignments.scope_type` + `scope_id`):

| scope_type | scope_id | Typical roles |
|---|---|---|
| `company` | – | Super Administrator, Owner, Owner Executive, Read-Only Auditor |
| `project` | project id | Facility Manager, Security Staff, Concierge Staff |
| `tower` | tower id | Tower-scoped Manager / Security (custom roles) |
| `unit` | unit id | Resident roles (owner-occupier, non-resident owner, tenant, household member) |

A user can hold several assignments (e.g. a manager of two projects who is also a resident of a unit).

**Delegation (`permission_limit`).** An assignment can carry a permission limit; effective permissions are
`role.permissions ∩ permission_limit`. Used for:
* household members — the primary resident chooses which delegable permissions they get;
* tenants — the unit owner grants a tenant set, within the maximum the Manager configures per project
  (`project_settings.tenant_max_permissions`).

**Coverage rules** (implemented once in `app/core/scope.py`):

| Grant | Target row covered when… |
|---|---|
| company | always |
| project | `row.project_id == scope_id` |
| tower | `row.tower_id == scope_id` or `row.unit_id ∈ units(tower)`; project-level rows of that project only for *project-content* permissions |
| unit | `row.unit_id == scope_id`; project-level rows of the unit's project only for *project-content* permissions |

*Project-content permissions* (residents may see project-wide content of their own project):
`view_community`, `book_amenity`, `vote_poll`, `rsvp_event`, `order_service`, `create_concierge_request`,
`report_incident`, `view_projects`.

Out-of-scope reads return **404** (never 403) so existence is not disclosed. Writes without permission inside scope
return 403.

## 2. Permission catalogue

| Group | Permission | Meaning |
|---|---|---|
| Core | `manage_company` | Edit company profile, branding, tax, locale |
| | `view_projects` / `manage_projects` | View / create-edit projects, towers, common areas, parking |
| | `view_units` / `manage_units` | View / edit units |
| | `view_residents` | See resident identities & contact (masked unless also `view_contact_details`) |
| | `view_contact_details` | See unmasked phone/email of residents/visitors |
| | `manage_occupancy` | Ownerships, tenancies, move-in/out, households |
| | `manage_users` / `manage_roles` | Users & invitations / roles & assignments |
| | `manage_settings` | Project settings, SLA policies, categories, master data |
| | `view_audit_logs` | Read audit log |
| | `manage_vendors` | Vendors / service partners |
| Property | `view_tickets` | Read service requests & work orders |
| | `create_ticket` | Raise a service request |
| | `manage_tickets` | Acknowledge, prioritise, internal notes, cancel, convert to work order |
| | `assign_work_order` | Create / assign / reassign work orders |
| | `update_work_order` | Progress updates (start/pause/complete) on work assigned to the user (no default role has it in the Vedant edition) |
| | `close_work_order` | Close/verify work orders |
| | `approve_work_order` | Approve work orders above the manager threshold |
| | `approve_high_value_work` | Approve work orders above the owner threshold |
| | `view_assets` / `manage_assets` | Asset register, downtime |
| | `manage_pm_schedules` | PM schedules & AMC contracts |
| | `manage_inspections` | Inspections |
| | `record_meter_readings` | Meter readings |
| | `view_defects` / `manage_defects` | DLP defect records |
| Household | `view_household` | Household profile, members, vehicles, pets, appliances, reminders (own unit) |
| | `manage_household` | Edit the above, delegate member permissions |
| | `view_household_private` | Domestic staff details, documents vault, concierge request contents |
| | `manage_domestic_staff` | Add / suspend / revoke domestic staff for the unit |
| | `manage_documents` | Upload / delete vault documents |
| Concierge | `create_concierge_request` | Raise requests, accept quotes |
| | `fulfil_concierge_request` | Desk: acknowledge, quote, progress, fulfil |
| | `manage_concierge_catalog` | Request types & partners |
| Essential services | `order_service` | Place orders, manage subscriptions |
| | `fulfil_service_order` | Provider/desk: day sheet, status, proof of delivery |
| | `manage_service_catalog` | Catalog, providers, slots |
| Community | `view_community` | Amenities, notices, polls, events of own project |
| | `book_amenity` | Book amenities |
| | `manage_amenities` | Amenities, rules, approve bookings |
| | `override_booking` | Force-book / cancel any booking |
| | `approve_visitor` | Create passes, approve walk-ins for the unit |
| | `manage_gate` | Gate console: verify, entries/exits, deliveries |
| | `view_visitor_logs` | Read gate logs in scope |
| | `publish_notice` / `create_poll` / `manage_events` | Community content |
| | `vote_poll` / `rsvp_event` | Participate |
| | `report_incident` / `manage_incidents` | Raise / handle incidents |
| Billing | `view_dues` | Dues, invoices, receipts, payment history |
| | `pay_dues` | Online payment (payment links) |
| | `generate_invoices` | Billing cycles & invoice generation |
| | `record_offline_payment` | Cheque / transfer / cash |
| | `waive_charges` | Request waivers & adjustments |
| | `approve_waiver` | Approve waivers |
| | `manage_charge_rules` | Charge types, rules, late fee config |
| | `view_collections` | Collections & outstanding analytics |
| Analytics / AI | `view_reports` | Operational reports in scope |
| | `view_portfolio_analytics` | Owner portfolio dashboard |
| | `access_ai_command_center` | Use the AI Command Center |
| | `view_approvals` | See approval queue in scope |

## 3. Default role matrix

Legend: ● granted by default.

Vedant edition: there are no Helpdesk, Vendor or Technician roles. The facility manager triages requests, gives each
job to a named in-house staff member, the in-house team as a whole or a vendor firm, and records the visit, start and
completion (field staff and vendors have no login). Managers add and deactivate staff and firms on *Team & vendors*
(`manage_vendors`). Migrations `0003` (helpdesk, vendor) and `0004` (technician) switch off existing grants of those
roles; `0005` turns each former technician into a named in-house staff member who keeps their jobs and schedules.
Residents are added by the facility manager (or the developer owner) on *Residents* (`view_residents` to see it,
`manage_occupancy` to add or end owners, tenants and family; sign-in status is shown only to them). A tenant added
by the manager waits for the owner's approval, as before; the owner approves or rejects it on their Home page
(only requests that name them as the approver are shown there). Clients can
still define their own roles through the roles API (a field role with `update_work_order` keeps the visit-code and
after-photo checks).

| Permission | Super Admin | Owner | Owner Exec | Facility Mgr | Security | Concierge | Resident Owner (occupier) | Non-resident Owner | Tenant | Household Member* | Auditor |
|---|---|---|---|---|---|---|---|---|---|---|---|
| manage_company | ● | ● | | | | | | | | | |
| view_projects | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| manage_projects | ● | ● | | ● | | | | | | | |
| view_units / manage_units | ●/● | ●/● | ●/ | ●/● | ●/ | ●/ | | | | | ●/ |
| view_residents | ● | | | ● | ● | ● | | | | | |
| view_contact_details | ● | | | ● | | ● | | | | | |
| manage_occupancy | ● | | | ● | | | | | | | |
| manage_users / manage_roles | ●/● | ●/● | | ●/ | | | | | | | |
| manage_settings | ● | ● | | ● | | | | | | | |
| view_audit_logs | ● | ● | | ● | | | | | | | ● |
| manage_vendors | ● | | | ● | | | | | | | |
| view_tickets | ● | ● | ● | ● | | | ● | ● | ● | ● | ● |
| create_ticket | ● | | | ● | | | ● | ● | ● | ● | |
| manage_tickets | ● | | | ● | | | | | | | |
| assign_work_order | ● | | | ● | | | | | | | |
| update_work_order | ● | | | ● | | | | | | | |
| close_work_order | ● | | | ● | | | | | | | |
| approve_work_order | ● | | | ● | | | | | | | |
| approve_high_value_work | ● | ● | | | | | | | | | |
| view_assets / manage_assets | ●/● | ●/ | ●/ | ●/● | | | | | | | ●/ |
| manage_pm_schedules | ● | | | ● | | | | | | | |
| manage_inspections | ● | | | ● | | | | | | | |
| record_meter_readings | ● | | | ● | | | | | | | |
| view_defects / manage_defects | ●/● | ●/● | ●/ | ●/● | | | | | | | ●/ |
| view_household | ● | | | | | | ● | | ● | ● | |
| manage_household | ● | | | | | | ● | | ● | | |
| view_household_private | | | | | | | ● | | ● | ● | |
| manage_domestic_staff | | | | | | | ● | | ● | | |
| manage_documents | | | | | | | ● | ● | ● | | |
| create_concierge_request | | | | | | | ● | ● | ● | ● | |
| fulfil_concierge_request | ● | | | ● | | ● | | | | | |
| manage_concierge_catalog | ● | | | ● | | | | | | | |
| order_service | | | | | | | ● | | ● | ● | |
| fulfil_service_order | ● | | | ● | | ● | | | | | |
| manage_service_catalog | ● | | | ● | | | | | | | |
| view_community | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| book_amenity | | | | | | | ● | | ● | ● | |
| manage_amenities | ● | | | ● | | | | | | | |
| override_booking | ● | | | ● | | | | | | | |
| approve_visitor | | | | | | | ● | | ● | ● | |
| manage_gate | ● | | | ● | ● | | | | | | |
| view_visitor_logs | ● | | | ● | ● | | ● | | ● | ● | |
| publish_notice / create_poll / manage_events | ● | | | ● | | | | | | | |
| vote_poll / rsvp_event | | | | | | | ● | ● | ● | ● | |
| report_incident | ● | | | ● | ● | | ● | ● | ● | ● | |
| manage_incidents | ● | | | ● | ● | | | | | | |
| view_dues | ● | | | ● | | | ● | ● | ● | ● | ● |
| pay_dues | | | | | | | ● | ● | ● | ● | |
| generate_invoices | ● | | | ● | | | | | | | |
| record_offline_payment | ● | | | ● | | | | | | | |
| waive_charges | ● | | | ● | | | | | | | |
| approve_waiver | ● | ● | | ● | | | | | | | |
| manage_charge_rules | ● | ● | | ● | | | | | | | |
| view_collections | ● | ● | ● | ● | | | | | | | ● |
| view_reports | ● | ● | ● | ● | | | | | | | ● |
| view_portfolio_analytics | ● | ● | ● | | | | | | | | |
| access_ai_command_center | ● | ● | ● | ● | | | ● | ● | ● | ● | |
| view_approvals | ● | ● | | ● | | | | | | | |

\* Household Member is the **maximum** a household member may receive. The actual set is the primary resident's
delegation (`permission_limit`), defaulting to `view_projects, view_community, view_household, view_tickets,
create_ticket, approve_visitor, view_visitor_logs, vote_poll, rsvp_event, report_incident,
access_ai_command_center, view_household_private` (approve visitors but **not** pay dues or order services unless
delegated).

Notes:
* **Super Administrator** deliberately lacks household-private permissions; platform admins do not browse residents'
  vaults. If a client must grant such access, it is an explicit, audited role change.
* **Owner** sees portfolio aggregates. It lacks `view_household_private`, `view_visitor_logs` and `view_residents`
  by default; Owner dashboards use aggregate queries only.
* **Approval of high-value work orders** above the Owner threshold needs `approve_high_value_work`; between the
  manager and owner threshold needs `approve_work_order`.
* Non-resident owner: billing, documents and tenant approval; no gate/household operations and **no access to the
  current (tenant) household's private data**. When a tenancy activates, the owners' `resident_owner` grants are
  switched to `non_resident_owner` automatically.

## 4. Masking rules

| Field | Unmasked for |
|---|---|
| Resident phone / email | the person themselves, users with `view_contact_details` in scope |
| Visitor phone | the host unit's residents, users with `manage_gate` in scope |
| Domestic staff phone | linked households (`view_household_private`), users with `manage_gate` in scope |

Masking format: `+91•••••••210`, `a•••@example.com`.
