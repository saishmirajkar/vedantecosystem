# Database Schema

> **Property factor edition (branch `scottish-factor`):** migration 0003 adds the title deed, statement, fund, budget, quote, contractor invoice, insurance, complaint, arrears and AI decision tables. See [PROPERTY_FACTOR_EDITION.md](PROPERTY_FACTOR_EDITION.md#data-model-migration-0003_property_factoring_scottish_edition).

PostgreSQL 16 is the single source of truth. Models live in `backend/app/modules/*/models.py`; migrations in
`backend/alembic/versions`. This document describes the logical design, relationships and integrity rules.

## 1. Conventions

* **UUID primary keys** (`uuid4`, generated in the application).
* **Money, areas, quantities: `NUMERIC`** (`Numeric(14,2)` money, `Numeric(10,2)` area, `Numeric(12,3)` quantity /
  meter values). Never floating point.
* **Timestamps: `timestamptz`**. `created_at`, `updated_at` on every table; `created_by`, `updated_by` (user id) on
  business tables. Business dates (due dates, billing periods, occurrence dates) are `date` in the project's timezone.
* **`project_id` on every operational table** that needs scoping, always indexed. Unit-bound tables also carry
  `unit_id`; tables with tower-level rows without a unit (common-area tickets, assets, notices) carry `tower_id`.
* Human-readable numbers (SR-000123, WO-…, INV-…) come from `document_sequences` (atomic `UPDATE … RETURNING`).
* **Soft deletion only where appropriate** (`is_active` / `status`). Ledger entries, payments, gate logs (until
  retention), approvals and audit logs are never deleted by ordinary operations. `ledger_entries` and `audit_logs`
  are protected by a trigger that rejects `UPDATE`/`DELETE`.
* JSONB is used for genuinely variable data only: project settings, checklists, concierge dynamic fields, audit
  diffs, AI cards. Anything queried relationally is a column.

## 2. Entity groups

### 2.1 Organisation, property and access

| Table | Key columns / notes |
|---|---|
| `companies` | name, legal_name, registration_number, company_type (developer/builder/fm_firm/rwa), address, contacts, logo_attachment_id, brand_primary, brand_accent, currency, timezone, locale, date_format, financial_year_start_month, tax_config (JSONB), setup_completed |
| `projects` | company_id, name, code (unique), address/city/state/country, latitude/longitude, project_type, rera_reference, handover_date, dlp_start, dlp_end, status, **settings (JSONB, validated by `ProjectSettings`)** |
| `towers` | project_id, name, code, floors_count — unique (project_id, code) |
| `unit_types` | name, category (apartment/villa/shop/plot/office), bedrooms |
| `units` | project_id, tower_id (nullable for villas/plots), unit_number (unique per project), unit_type_id, floor, carpet_area, super_area, facing, status (vacant/owner_occupied/tenanted/under_handover), handover_date |
| `common_areas` | project_id, tower_id, name, area_type |
| `parking_slots` | project_id, tower_id, code (unique per project), slot_type (car/two_wheeler/visitor/ev), unit_id (allocation), vehicle_id |
| `users` | email (unique, citext-like lower index), phone, full_name, password_hash, is_active, last_login_at, invite/reset token hashes + expiry, preferred_locale |
| `roles` | key (unique), name, description, is_system, default_scope_type |
| `permissions` | key (PK), group, description |
| `role_permissions` | (role_id, permission_key) PK |
| `user_role_assignments` | user_id, role_id, scope_type, scope_id, **project_id (resolved)**, permission_limit (text[] nullable), source (manual/ownership/tenancy/household_member), source_id, is_active, starts_at, ends_at |
| `refresh_tokens` | user_id, token_hash (unique), family_id, expires_at, revoked_at, replaced_by_id |
| `otp_codes` | destination, code_hash, purpose, expires_at, attempts, consumed_at |
| `staff_profiles` | user_id, project_id, staff_type (technician/security/concierge/helpdesk/provider), skills (text[]), employee_code, vendor_id, service_provider_id |
| `vendors` | name, contact_name, phone, email, services (text[] — replaces a separate `vendor_services` table), contract_status, kyc_status, rating, is_active |

### 2.2 Occupancy

| Table | Notes |
|---|---|
| `unit_ownerships` | unit_id, project_id, user_id, share_percent, is_primary, resides (owner-occupier vs non-resident), from_date, to_date |
| `tenancies` | unit_id, project_id, tenant_user_id, lease_start, lease_end, status (pending_owner_approval/active/ended/rejected), granted_permissions (text[]), approval_id |
| `households` | unit_id, project_id, name, primary_user_id, active_from, active_to, emergency_contacts (JSONB) |
| `household_members` | household_id, unit_id, project_id, user_id (nullable), full_name, relation, phone, email, member_type (owner/tenant/family/other), delegated_permissions (text[]), is_active, from_date, to_date |
| `move_events` | unit_id, project_id, household_id, event_type (move_in/move_out), status, scheduled_date, completed_at, inspection_id, notes |

History is preserved: moving out sets `to_date`/`active_to` and deactivates role assignments; nothing is deleted.

### 2.3 Property management

| Table | Notes |
|---|---|
| `ticket_categories` | parent_id, code, name, default_priority, keywords (text[]), is_active |
| `sla_policies` | project_id (null = default), category_id (null = any), priority, response_minutes, resolution_minutes, business_hours_only |
| `service_requests` | number, project_id, tower_id, unit_id, common_area_id, raised_by, category_id, title, description, resident_urgency, priority, priority_source, status, preferred_slot_start/end, is_dlp_defect, response_due_at, resolution_due_at, responded_at, resolved_at, closed_at, response_breached, resolution_breached, escalation_level, rating, rating_comment, reopen_count, on_hold_reason, cancel_reason |
| `service_request_events` | status transitions (from/to, actor, note) |
| `service_request_comments` | author_id, body, is_internal (hidden from residents) |
| `work_orders` | number, project_id, tower_id, unit_id, service_request_id, pm_schedule_id, pm_due_date, asset_id, inspection_item_id, source, title, scope, checklist (JSONB), assignee_user_id, vendor_id, status, estimated_cost, actual_cost, materials (JSONB), time_spent_minutes, scheduled_start, started_at, completed_at, approval_id, visit_otp_hash, visit_confirmed_at — **unique (pm_schedule_id, pm_due_date)** |
| `work_order_events` | status transitions |
| `asset_categories` | name, code |
| `assets` | project_id, tower_id, common_area_id, category_id, code (unique per project), name, make, model, serial_number, install_date, warranty_end, amc_contract_id, criticality, status |
| `asset_downtime_logs` | asset_id, project_id, started_at, ended_at, reason, work_order_id |
| `pm_schedules` | asset_id, project_id, title, frequency, interval_days, checklist, next_due_date, default_assignee_id, default_vendor_id, is_active |
| `amc_contracts` | project_id, vendor_id, title, start_date, end_date, contract_value, visit_frequency, renewal_reminder_days, status |
| `inspections` / `inspection_items` | inspection_type (move_in/move_out/fire_safety/housekeeping/custom), unit_id / common_area_id, status, items with result (ok/issue/na), notes, photo, linked work_order_id |
| `meter_readings` | project_id, unit_id, asset_id, meter_type, meter_ref, reading_value, reading_at, consumption, is_anomaly, anomaly_reason |
| `defect_records` | project_id, tower_id, unit_id, service_request_id (unique), category_id, contractor_vendor_id, root_cause, status, resolution, is_repeat |

### 2.4 Household

| Table | Notes |
|---|---|
| `domestic_staff` | project_id, full_name, staff_role, phone, photo_attachment_id, verification_status (not_verified/verified_by_management/police_verification_submitted), id_document_attachment_id (restricted; disabled by policy by default). **No government ID numbers.** |
| `domestic_staff_unit_links` | staff_id, unit_id, household_id, project_id, unique (staff_id, household_id), working_days (int[]), start_time, end_time, status (active/suspended/revoked), visitor_pass_id (recurring staff pass) |
| staff attendance | **derived** from `gate_entries` where `domestic_staff_id` is set (no separate `staff_attendance_logs` table — avoids double bookkeeping) |
| `vehicles` | project_id, unit_id, household_id, vehicle_type, registration_number, make_model, color, tag_id, parking_slot_id |
| `pets` | project_id, unit_id, household_id, pet_type, name, breed, vaccination_due_date |
| `home_appliances` | project_id, unit_id, household_id, appliance_type, brand, model, purchase_date, warranty_end, service_interval_days, last_service_date, next_service_date |
| `household_reminders` | project_id, unit_id, household_id, title, reminder_type, due_date, recurrence, interval_days, appliance_id, status, last_notified_on |
| `household_documents` | project_id, unit_id, household_id, title, doc_type, attachment_id, expires_on, uploaded_by |

Household-owned rows carry `household_id`: when a unit's occupancy changes (e.g. a tenant moves in), the new
household starts with an empty vault, staff list and vehicle list, and the previous household's private rows stay
attached to the ended household (retained per policy, not visible to the new occupants).

### 2.5 Concierge

| Table | Notes |
|---|---|
| `concierge_request_types` | project_id (null = all), code, name, description, fields_schema (JSONB), sla_minutes, pricing_model (free/fixed/quote/pass_through), fixed_fee, service_fee, team, is_active |
| `concierge_partners` | name, services, service_area, rates_note, rating, contact_phone, is_active (internal only) |
| `concierge_requests` | number, project_id, unit_id, requested_by, request_type_id, details (JSONB), notes, preferred_at, status, assigned_to, partner_id, accepted_quote_id, fulfilment_reference, charge_posted_at, rating |
| `concierge_request_events` | status transitions |
| `concierge_quotes` | request_id, project_id, version, amount, service_fee, tax_amount, total, scope_description, valid_until, status (sent/accepted/superseded/declined/expired), params_hash, accepted_by, accepted_at |

### 2.6 Essential services

| Table | Notes |
|---|---|
| `service_categories` | code, name, kind (groceries/laundry/cleaning/car_wash/pest_control/other) |
| `service_providers` | name, vendor_id, phone, cutoff_time, slot_templates (JSONB: weekday → [{start,end,capacity}]), is_active |
| `provider_project_assignments` | provider_id, project_id, category_id — unique (project_id, category_id, provider_id) |
| `service_catalog_items` | category_id, provider_id, name, description, unit_of_measure, price, tax_rate, is_visit, lead_time_hours, available_days (int[]), is_active |
| `service_slots` | project_id, provider_id, slot_date, start_time, end_time, capacity, booked — unique (provider_id, project_id, slot_date, start_time); atomic `booked < capacity` increment prevents overbooking |
| `service_orders` | number, project_id, unit_id, placed_by, provider_id, category_id, slot_id, scheduled_date, status, instructions, subtotal, tax_amount, total, subscription_id, occurrence_date, failure_reason, delivered_at, confirmed_at, charged_at — **unique (subscription_id, occurrence_date)** |
| `service_order_items` | order_id, catalog_item_id, name, quantity, unit_price, tax_rate, line_total |
| `service_subscriptions` | project_id, unit_id, created_by, provider_id, catalog_item_id, quantity, frequency, days_of_week, interval_days, start_date, end_date, unit_price (locked at subscription), status, generated_through |
| `subscription_pauses` | subscription_id, project_id, pause_type (skip/vacation/pause), start_date, end_date, is_cancelled |
| `delivery_proofs` | order_id, project_id, proof_type (photo/otp), attachment_id, otp_verified, recorded_by |

### 2.7 Community

| Table | Notes |
|---|---|
| `amenities` | project_id, tower_id, name, amenity_type, booking_mode (exclusive/shared), capacity, slot_minutes, open_time, close_time, advance_days, max_bookings_per_unit, limit_period (week/month), fee, deposit, cancellation_hours, requires_approval, guests_allowed, blackout_dates (date[]), is_active — **rules are columns of `amenities`** (no separate `amenity_rules` table: one-to-one) |
| `amenity_bookings` | number, project_id, amenity_id, unit_id, booked_by, starts_at, ends_at, is_exclusive, participants, fee, deposit, status, approval_id, cancel_reason — **EXCLUDE USING gist (amenity_id =, tstzrange(starts_at, ends_at) &&) WHERE is_exclusive AND status IN active states** |
| `visitor_passes` | project_id, tower_id, unit_id, created_by, pass_type (guest/delivery/cab/service/domestic_staff), guest_name, guest_phone, vehicle_number, valid_from, valid_until, single_use, max_uses, use_count, code (numeric, cryptographically random), token (128-bit, for QR), status (active/used/expired/revoked), domestic_staff_link_id — **unique (project_id, code) WHERE status = 'active'**, unique token |
| `gate_entries` | project_id, tower_id, unit_id, visitor_pass_id, entry_type, visitor_name, visitor_phone, vehicle_number, company_name, approval_status (pre_approved/pending/approved/rejected/timed_out/phone_approved/phone_rejected), approval_requested_at, approval_decided_by, entered_at, exited_at, expected_exit_at, leave_at_gate, logged_by, domestic_staff_id, anonymised_at |
| `notices` | project_id, title, body, category, audience (JSONB: scope all/towers/owners/tenants + tower_ids), is_urgent, is_pinned, publish_at, expires_at, status |
| `notice_reads` | notice_id, user_id — unique |
| `polls` / `poll_options` | voting_basis (unit/resident), selection (single/multiple), audience, opens_at, closes_at, results_visibility, is_anonymous, status |
| `poll_ballots` | poll_id, voter_key (unit id or user id per basis), unit_id, user_id — **unique (poll_id, voter_key)** |
| `poll_votes` | ballot_id, poll_id, option_id — unique (ballot_id, option_id) |
| `events` / `event_rsvps` | venue, amenity_booking_id, starts_at, ends_at, capacity, fee; RSVP unique (event_id, unit_id) with attendees |
| `community_incidents` | number, project_id, tower_id, unit_id, reported_by, incident_type, description, location, severity, is_alert, status, resolution |
| `emergency_contacts` | project_id, name, category, phone, sort_order |
| `directory_profiles` | user_id, project_id, opt-in flags (show_name, show_unit, show_profession), profession — nothing shown unless opted in |

### 2.8 Billing

| Table | Notes |
|---|---|
| `charge_types` | code, name, category (maintenance/sinking_fund/amenity_fee/service_charge/concierge_fee/late_fee/penalty/other), default_tax_rate |
| `charge_rules` | project_id, charge_type_id, basis (flat/per_sqft_carpet/per_sqft_super/per_unit_type), rate, unit_type_rates (JSONB), frequency, effective_from, effective_to, is_active |
| `billing_cycles` | project_id, label, period_start, period_end, due_date, status, generated_at — unique (project_id, period_start, period_end) |
| `invoices` | number, project_id, tower_id, unit_id, billing_cycle_id, invoice_type (cycle/adhoc), issue_date, due_date, subtotal, tax_amount, total, amount_paid, status — **unique (unit_id, billing_cycle_id)** for cycle invoices |
| `invoice_lines` | invoice_id, project_id, charge_type_id, description, quantity, rate, amount, tax_rate, tax_amount, total, source_type, source_id — **unique (invoice_id, charge_type_id) WHERE source_id IS NULL** (one cycle charge per type per unit per cycle), **unique (source_type, source_id)** (a booking/order/request is billed once) |
| `pending_charges` | project_id, unit_id, charge_type_id, description, amount, tax_amount, source_type, source_id (unique), invoice_line_id — used when the project bills ad-hoc charges consolidated per cycle |
| `unit_accounts` | unit_id (PK), project_id, balance — row-locked when appending to the ledger |
| `ledger_entries` | project_id, unit_id, entry_type (invoice/payment/credit/waiver/refund/late_fee/opening_balance/adjustment), debit, credit, balance_after, reference_type, reference_id, description — **append-only (trigger)**, unique (entry_type, reference_type, reference_id) |
| `payments` | number, project_id, unit_id, amount, method, status, gateway, gateway_order_id (unique), gateway_payment_id, reference, attachment_id, recorded_by, paid_at, failure_reason. **No card or bank account numbers.** |
| `payment_allocations` | payment_id, invoice_id, amount (FIFO allocation to oldest open invoice) |
| `payment_gateway_events` | provider, event_id — **unique (provider, event_id)** (webhook idempotency), event_type, payload, signature_valid, processed_at, payment_id |
| `receipts` | number, payment_id (unique), project_id, unit_id, amount, issued_at |
| `waivers` | project_id, unit_id, invoice_id, amount, reason, status, requested_by, approval_id, ledger_entry_id |

### 2.9 AI infrastructure

| Table | Notes |
|---|---|
| `agents` | key (PK), name, department, description, version, status, required_permission — synced from the in-code registry at startup; status can be toggled by admins |
| `agent_tools` | agent_key, name, kind (read/draft/execute), required_permission, description |
| `conversations` | user_id, title, active_unit_id, active_project_id, is_archived |
| `messages` | conversation_id, role, content, cards (JSONB), agents (text[]), usage (JSONB) |
| `agent_execution_logs` | conversation_id, user_id, agent_key, tool_name, tool_kind, input_redacted, output_summary, status, error, latency_ms, provider, model |
| `action_drafts` | conversation_id, user_id, agent_key, action_type, params, params_hash, summary, status (pending/executed/cancelled/expired/failed/pending_approval), expires_at, result_entity_type, result_entity_id, result, error |
| `action_approvals` | generic human-approval record: action_type, params, params_hash, project_id, requested_by, required_permission, status (pending/approved/rejected/expired/executed/failed), decided_by, decided_at, decision_note, expires_at, execution_result, entity_type, entity_id |

### 2.10 System

| Table | Notes |
|---|---|
| `audit_logs` | actor_id, actor_type (user/system/ai), action, entity_type, entity_id, project_id, changes (JSONB), request_id — append-only |
| `notifications` | user_id, project_id, category, title, body, link, priority, read_at, channels_sent (text[]) |
| `notification_preferences` | user_id (unique), channels per category (JSONB), quiet_hours_start/end |
| `attachments` | project_id, owner_type, owner_id, storage_key, filename, content_type, size_bytes, checksum, scan_status, uploaded_by, is_private |
| `system_settings` | key (PK), value (JSONB) — company-wide settings |
| `idempotency_keys` | key, user_id, endpoint, request_hash, response_status, response_body, created_at — unique (user_id, endpoint, key) |
| `data_retention_policies` | entity (gate_entries/visitor_passes/notifications/…), retention_days, action (anonymise/delete) |
| `consent_records` | user_id, consent_type, granted, recorded_at |
| `data_requests` | user_id, request_type (export/deletion), status, notes, completed_at |
| `document_sequences` | key (PK), value |

## 3. Integrity rules (enforced in the database)

| Rule | Mechanism |
|---|---|
| Ledger is append-only | `BEFORE UPDATE OR DELETE` trigger raises; balance in `unit_accounts` updated in the same transaction under `SELECT … FOR UPDATE` |
| Ledger entry posted once per source | unique (entry_type, reference_type, reference_id) |
| Amenity double booking (exclusive) | `EXCLUDE USING gist` on `tstzrange` (needs `btree_gist`) |
| Shared amenity capacity | transactional check with `SELECT … FOR UPDATE` on the amenity row |
| Poll vote basis | unique (poll_id, voter_key) on `poll_ballots` |
| Subscription → order | unique (subscription_id, occurrence_date) |
| Cycle invoice | unique (unit_id, billing_cycle_id); line unique (invoice_id, charge_type_id) for cycle lines |
| Charge a source once | unique (source_type, source_id) on `invoice_lines` and `pending_charges` |
| PM work order | unique (pm_schedule_id, pm_due_date) |
| Visitor code | unique (project_id, code) WHERE status='active'; token unique; codes from `secrets` |
| Webhook replay | unique (provider, event_id) on `payment_gateway_events` |
| Slot overbooking | `UPDATE service_slots SET booked = booked + 1 WHERE id = :id AND booked < capacity` |
| API retries | `idempotency_keys` unique (user_id, endpoint, key) |

## 4. ER diagrams

### 4.1 Core & occupancy

```mermaid
erDiagram
  companies ||--o{ projects : has
  projects ||--o{ towers : has
  projects ||--o{ units : has
  towers ||--o{ units : contains
  unit_types ||--o{ units : types
  projects ||--o{ common_areas : has
  projects ||--o{ parking_slots : has
  units ||--o{ parking_slots : allocated
  users ||--o{ user_role_assignments : holds
  roles ||--o{ user_role_assignments : granted
  roles ||--o{ role_permissions : has
  permissions ||--o{ role_permissions : in
  users ||--o{ refresh_tokens : has
  units ||--o{ unit_ownerships : owned_by
  users ||--o{ unit_ownerships : owns
  units ||--o{ tenancies : leased
  users ||--o{ tenancies : tenant
  units ||--o{ households : houses
  households ||--o{ household_members : includes
  units ||--o{ move_events : records
  users ||--o{ staff_profiles : staff
  vendors ||--o{ staff_profiles : employs
```

### 4.2 Property management

```mermaid
erDiagram
  ticket_categories ||--o{ service_requests : categorises
  units ||--o{ service_requests : raised_for
  common_areas ||--o{ service_requests : about
  service_requests ||--o{ service_request_events : history
  service_requests ||--o{ service_request_comments : thread
  service_requests ||--o{ work_orders : spawns
  service_requests ||--o| defect_records : flagged
  work_orders ||--o{ work_order_events : history
  assets ||--o{ work_orders : maintained_by
  asset_categories ||--o{ assets : types
  assets ||--o{ asset_downtime_logs : downtime
  assets ||--o{ pm_schedules : scheduled
  pm_schedules ||--o{ work_orders : generates
  amc_contracts ||--o{ assets : covers
  vendors ||--o{ amc_contracts : provides
  vendors ||--o{ work_orders : assigned
  inspections ||--o{ inspection_items : has
  inspection_items ||--o| work_orders : raises
  units ||--o{ meter_readings : metered
  action_approvals ||--o| work_orders : approves
```

### 4.3 Household, concierge, essential services

```mermaid
erDiagram
  domestic_staff ||--o{ domestic_staff_unit_links : serves
  units ||--o{ domestic_staff_unit_links : employs
  domestic_staff_unit_links ||--o| visitor_passes : pass
  units ||--o{ vehicles : owns
  parking_slots ||--o| vehicles : parks
  units ||--o{ pets : has
  units ||--o{ home_appliances : has
  home_appliances ||--o{ household_reminders : reminds
  units ||--o{ household_documents : stores
  attachments ||--o| household_documents : file
  concierge_request_types ||--o{ concierge_requests : typed
  units ||--o{ concierge_requests : requests
  concierge_requests ||--o{ concierge_quotes : quoted
  concierge_requests ||--o{ concierge_request_events : history
  concierge_partners ||--o{ concierge_requests : fulfils
  service_categories ||--o{ service_catalog_items : groups
  service_providers ||--o{ service_catalog_items : offers
  service_providers ||--o{ provider_project_assignments : serves
  service_providers ||--o{ service_slots : capacity
  units ||--o{ service_orders : orders
  service_orders ||--o{ service_order_items : lines
  service_slots ||--o{ service_orders : booked
  service_subscriptions ||--o{ service_orders : generates
  service_subscriptions ||--o{ subscription_pauses : paused
  service_orders ||--o{ delivery_proofs : proven
```

### 4.4 Community & billing

```mermaid
erDiagram
  amenities ||--o{ amenity_bookings : booked
  units ||--o{ amenity_bookings : books
  units ||--o{ visitor_passes : hosts
  visitor_passes ||--o{ gate_entries : used_by
  units ||--o{ gate_entries : visited
  notices ||--o{ notice_reads : read
  polls ||--o{ poll_options : offers
  polls ||--o{ poll_ballots : cast
  poll_ballots ||--o{ poll_votes : selects
  events ||--o{ event_rsvps : rsvps
  projects ||--o{ community_incidents : reports
  projects ||--o{ emergency_contacts : lists
  charge_types ||--o{ charge_rules : priced
  projects ||--o{ billing_cycles : bills
  billing_cycles ||--o{ invoices : generates
  units ||--o{ invoices : billed
  invoices ||--o{ invoice_lines : lines
  units ||--|| unit_accounts : balance
  units ||--o{ ledger_entries : ledger
  units ||--o{ payments : pays
  payments ||--o{ payment_allocations : allocates
  invoices ||--o{ payment_allocations : settled_by
  payments ||--o| receipts : receipt
  payments ||--o{ payment_gateway_events : webhooks
  invoices ||--o{ waivers : waived
```

### 4.5 AI & system

```mermaid
erDiagram
  users ||--o{ conversations : owns
  conversations ||--o{ messages : contains
  conversations ||--o{ action_drafts : proposes
  conversations ||--o{ agent_execution_logs : logs
  agents ||--o{ agent_tools : exposes
  action_drafts ||--o| action_approvals : escalates
  users ||--o{ notifications : receives
  users ||--o| notification_preferences : prefers
  users ||--o{ audit_logs : acts
```

## 5. Opening balances and reconciliation

When a project migrates from a previous system:

1. Import units and occupancy (CSV via the onboarding scripts).
2. Post an **opening balance** per unit with `POST /billing/opening-balances` (Manager with `generate_invoices`), or
   `infrastructure/scripts/import_opening_balances.py` for bulk CSV (`unit_number,amount,as_of`). Each creates one
   `ledger_entries` row of type `opening_balance` (debit if owed, credit if advance) — unique per unit, so re-running
   the import does not double post.
3. Reconciliation: `GET /reports/dues-reconciliation` compares, per unit, the sum of ledger debits/credits with
   invoices − allocations − waivers and the `unit_accounts.balance`; any mismatch is flagged.
