"""Default permission catalogue and roles. Mirrors docs/ROLES_AND_PERMISSIONS.md.

Roles are seeded from here at install time and are editable afterwards. Code checks permissions, never role keys —
except for the occupancy service, which needs to know which default role to assign to owners/tenants/members.
"""

from __future__ import annotations

PERMISSIONS: dict[str, tuple[str, str]] = {
    # core
    "manage_company": ("core", "Edit company profile, branding, tax and locale"),
    "view_projects": ("core", "View projects, towers and common areas"),
    "manage_projects": ("core", "Create and edit projects, towers, common areas and parking"),
    "view_units": ("core", "View units"),
    "manage_units": ("core", "Create and edit units"),
    "view_residents": ("core", "View resident identities"),
    "view_contact_details": ("core", "View unmasked phone numbers and emails"),
    "manage_occupancy": ("core", "Manage ownerships, tenancies, households and move-in/out"),
    "manage_users": ("core", "Create, invite and deactivate users"),
    "manage_roles": ("core", "Manage roles and role assignments"),
    "manage_settings": ("core", "Manage project settings and master data"),
    "view_audit_logs": ("core", "Read the audit log"),
    "manage_vendors": ("core", "Manage vendors and service partners"),
    # property
    "view_tickets": ("property", "View service requests and work orders"),
    "create_ticket": ("property", "Raise service requests"),
    "manage_tickets": ("property", "Acknowledge, prioritise and manage service requests"),
    "assign_work_order": ("property", "Create and assign work orders"),
    "update_work_order": ("property", "Update progress on assigned work orders"),
    "close_work_order": ("property", "Verify and close work orders"),
    "approve_work_order": ("property", "Approve work orders above the manager threshold"),
    "approve_high_value_work": ("property", "Approve work orders above the owner threshold"),
    "view_assets": ("property", "View the asset register"),
    "manage_assets": ("property", "Manage assets and downtime"),
    "manage_pm_schedules": ("property", "Manage preventive maintenance schedules and AMC contracts"),
    "manage_inspections": ("property", "Manage inspections"),
    "record_meter_readings": ("property", "Record utility meter readings"),
    "view_defects": ("property", "View DLP defect records"),
    "manage_defects": ("property", "Manage DLP defect records"),
    # household
    "view_household": ("household", "View household profile, members, vehicles, pets, appliances and reminders"),
    "manage_household": ("household", "Edit household data and delegate member permissions"),
    "view_household_private": ("household", "View domestic staff, documents vault and concierge request contents"),
    "manage_domestic_staff": ("household", "Add, suspend and revoke domestic staff"),
    "manage_documents": ("household", "Upload and delete documents in the household vault"),
    # concierge
    "create_concierge_request": ("concierge", "Raise concierge requests and accept quotes"),
    "fulfil_concierge_request": ("concierge", "Acknowledge, quote and fulfil concierge requests"),
    "manage_concierge_catalog": ("concierge", "Manage concierge request types and partners"),
    # essential services
    "order_service": ("essential_services", "Place service orders and manage subscriptions"),
    "fulfil_service_order": ("essential_services", "Fulfil service orders (day sheet, proof of delivery)"),
    "manage_service_catalog": ("essential_services", "Manage service catalog, providers and slots"),
    # community
    "view_community": ("community", "View amenities, notices, polls and events"),
    "book_amenity": ("community", "Book amenities"),
    "manage_amenities": ("community", "Manage amenities and approve bookings"),
    "override_booking": ("community", "Force-book or cancel any booking"),
    "approve_visitor": ("community", "Create visitor passes and approve walk-in visitors"),
    "manage_gate": ("community", "Operate the gate console"),
    "view_visitor_logs": ("community", "View gate logs"),
    "publish_notice": ("community", "Publish notices"),
    "create_poll": ("community", "Create polls"),
    "manage_events": ("community", "Create and manage events"),
    "vote_poll": ("community", "Vote in polls"),
    "rsvp_event": ("community", "RSVP to events"),
    "report_incident": ("community", "Report incidents and raise alerts"),
    "manage_incidents": ("community", "Handle incidents"),
    # billing
    "view_dues": ("billing", "View dues, invoices, receipts and payment history"),
    "pay_dues": ("billing", "Pay dues online"),
    "generate_invoices": ("billing", "Manage billing cycles and generate invoices"),
    "record_offline_payment": ("billing", "Record cheque, bank transfer and cash payments"),
    "waive_charges": ("billing", "Request waivers and ledger adjustments"),
    "approve_waiver": ("billing", "Approve waivers and adjustments"),
    "manage_charge_rules": ("billing", "Manage charge types, rules and late-fee configuration"),
    "view_collections": ("billing", "View collections and outstanding analytics"),
    # analytics / ai
    "view_reports": ("analytics", "View operational reports"),
    "view_portfolio_analytics": ("analytics", "View the owner portfolio dashboard"),
    "access_ai_command_center": ("ai", "Use the AI Command Center"),
    # property factoring (Scottish edition)
    "view_factor_info": ("factoring", "View title-deed responsibilities, the Written Statement of Services, budgets, "
                                      "funds and insurance of the development"),
    "manage_deeds": ("factoring", "Edit cost groups, title-deed shares, responsibilities and the statement of services"),
    "manage_funds": ("factoring", "Record fund movements and prepare budgets"),
    "manage_quotes": ("factoring", "Request, compare and award contractor quotations"),
    "submit_quote": ("factoring", "Submit quotations and invoices as a contractor"),
    "approve_contractor_invoice": ("factoring", "Approve contractor invoices for payment above the AI's limit"),
    "pay_contractors": ("factoring", "Record payments to contractors"),
    "manage_insurance": ("factoring", "Manage buildings insurance policies, renewals and claims"),
    "report_insurance_claim": ("factoring", "Report an insured incident"),
    "raise_complaint": ("factoring", "Raise a complaint and escalate it to stage 2"),
    "manage_complaints": ("factoring", "Acknowledge and respond to complaints"),
    "view_ai_decisions": ("factoring", "View the AI decision log"),
    "override_ai_decision": ("factoring", "Override AI decisions and change the AI's limits"),
    "view_approvals": ("core", "View the approvals queue"),
}

#: Permissions for which a unit/tower grant also covers project-level content of the grant's project.
PROJECT_CONTENT_PERMISSIONS: frozenset[str] = frozenset({
    "view_community", "book_amenity", "vote_poll", "rsvp_event", "order_service", "create_concierge_request",
    "report_incident", "view_projects", "view_factor_info", "raise_complaint", "report_insurance_claim",
})

#: Permissions a unit owner may delegate to household members / grant to tenants.
DELEGABLE_PERMISSIONS: frozenset[str] = frozenset({
    "view_projects", "view_community", "view_household", "manage_household", "view_household_private",
    "manage_domestic_staff", "manage_documents", "view_tickets", "create_ticket", "approve_visitor", "view_factor_info",
    "view_visitor_logs", "vote_poll", "rsvp_event", "report_incident", "book_amenity", "order_service",
    "create_concierge_request", "view_dues", "pay_dues", "access_ai_command_center",
})

DEFAULT_MEMBER_PERMISSIONS: list[str] = [
    "view_projects", "view_community", "view_household", "view_household_private", "view_tickets", "create_ticket",
    "approve_visitor", "view_visitor_logs", "vote_poll", "rsvp_event", "report_incident", "access_ai_command_center",
]

_ALL = set(PERMISSIONS)
_HOUSEHOLD_PRIVATE = {"view_household_private", "manage_domestic_staff", "manage_documents"}
_RESIDENT_ONLY = {"order_service", "book_amenity", "approve_visitor", "vote_poll", "rsvp_event", "pay_dues",
                  "create_concierge_request", "view_household", "manage_household"}

_HOMEOWNER_FACTOR = {"view_factor_info", "raise_complaint", "report_insurance_claim"}
_FACTOR_MANAGER = {"view_factor_info", "manage_deeds", "manage_funds", "manage_quotes", "approve_contractor_invoice",
                   "manage_insurance", "report_insurance_claim", "manage_complaints", "view_ai_decisions",
                   "override_ai_decision"}

_RESIDENT_OWNER = {
    "view_factor_info", "raise_complaint", "report_insurance_claim",
    "view_projects", "view_tickets", "create_ticket", "view_household", "manage_household", "view_household_private",
    "manage_domestic_staff", "manage_documents", "create_concierge_request", "order_service", "view_community",
    "book_amenity", "approve_visitor", "view_visitor_logs", "vote_poll", "rsvp_event", "report_incident", "view_dues",
    "pay_dues", "access_ai_command_center",
}

ROLES: dict[str, dict] = {
    "super_admin": {
        "name": "Super Administrator", "scope": "company", "shell": "manager",
        "description": "Platform installation and configuration",
        "permissions": _ALL - _HOUSEHOLD_PRIVATE - _RESIDENT_ONLY,
    },
    "owner": {
        "name": "Factor Director", "scope": "company", "shell": "owner",
        "description": "Portfolio owner: aggregated operational, collection and satisfaction view",
        "permissions": {
            "manage_company", "view_projects", "manage_projects", "view_units", "manage_units", "manage_users",
            "manage_roles", "manage_settings", "view_audit_logs", "view_tickets", "approve_high_value_work",
            "view_assets", "view_defects", "manage_defects", "view_community", "approve_waiver", "manage_charge_rules",
            "view_collections", "view_reports", "view_portfolio_analytics", "access_ai_command_center",
            "view_approvals", "view_factor_info", "approve_contractor_invoice", "view_ai_decisions",
            "override_ai_decision", "manage_deeds",
        },
    },
    "owner_executive": {
        "name": "Owner Executive (read-only)", "scope": "company", "shell": "owner",
        "description": "Read-only portfolio access",
        "permissions": {"view_projects", "view_units", "view_tickets", "view_assets", "view_defects",
                        "view_community", "view_collections", "view_reports", "view_portfolio_analytics",
                        "access_ai_command_center"},
    },
    "facility_manager": {
        "name": "Property Manager", "scope": "project", "shell": "manager",
        "description": "Runs assigned projects day to day",
        "permissions": {
            "view_projects", "manage_projects", "view_units", "manage_units", "view_residents",
            "view_contact_details", "manage_occupancy", "manage_users", "manage_settings", "view_audit_logs",
            "manage_vendors", "view_tickets", "create_ticket", "manage_tickets", "assign_work_order",
            "update_work_order", "close_work_order", "approve_work_order", "view_assets", "manage_assets",
            "manage_pm_schedules", "manage_inspections", "record_meter_readings", "view_defects", "manage_defects",
            "fulfil_concierge_request", "manage_concierge_catalog", "fulfil_service_order", "manage_service_catalog",
            "view_community", "manage_amenities", "override_booking", "manage_gate", "view_visitor_logs",
            "publish_notice", "create_poll", "manage_events", "report_incident", "manage_incidents", "view_dues",
            "generate_invoices", "record_offline_payment", "waive_charges", "approve_waiver", "manage_charge_rules",
            "view_collections", "view_reports", "access_ai_command_center", "view_approvals",
        } | _FACTOR_MANAGER,
    },
    "finance_officer": {
        "name": "Finance Officer", "scope": "project", "shell": "manager",
        "description": "Factoring fees, contractor payments, funds, budgets and arrears",
        "permissions": {"view_projects", "view_units", "view_residents", "view_contact_details", "view_tickets",
                        "view_dues", "generate_invoices", "record_offline_payment", "waive_charges",
                        "manage_charge_rules", "view_collections", "view_reports", "access_ai_command_center",
                        "view_approvals", "view_factor_info", "manage_funds", "approve_contractor_invoice",
                        "pay_contractors", "view_ai_decisions"},
    },
    "contractor": {
        "name": "Contractor", "scope": "project", "shell": "contractor",
        "description": "Approved contractor: quotations, instructed jobs and invoices",
        "permissions": {"view_projects", "view_tickets", "update_work_order", "submit_quote"},
    },
    "helpdesk": {
        "name": "Helpdesk Executive", "scope": "project", "shell": "manager",
        "description": "Front-line ticket and community desk",
        "permissions": {"view_projects", "view_units", "view_residents", "view_contact_details", "view_tickets",
                        "create_ticket", "manage_tickets", "assign_work_order", "view_assets", "manage_inspections",
                        "record_meter_readings", "view_community", "manage_amenities", "publish_notice",
                        "create_poll", "manage_events", "report_incident", "manage_incidents", "view_dues",
                        "view_reports", "access_ai_command_center"},
    },
    "technician": {
        "name": "Technician / Maintenance Staff", "scope": "project", "shell": "technician",
        "description": "Works assigned work orders",
        "permissions": {"view_projects", "view_tickets", "update_work_order", "view_assets", "manage_inspections",
                        "record_meter_readings", "view_community", "report_incident"},
    },
    "security": {
        "name": "Security / Gate Staff", "scope": "project", "shell": "gate",
        "description": "Gate console operations",
        "permissions": {"view_projects", "view_units", "view_residents", "view_community", "manage_gate",
                        "view_visitor_logs", "report_incident", "manage_incidents"},
    },
    "concierge_staff": {
        "name": "Concierge / Service Desk Staff", "scope": "project", "shell": "desk",
        "description": "Concierge and essential-service fulfilment",
        "permissions": {"view_projects", "view_units", "view_residents", "view_contact_details", "view_community",
                        "fulfil_concierge_request", "fulfil_service_order"},
    },
    "vendor": {
        "name": "Vendor / Service Partner", "scope": "project", "shell": "desk",
        "description": "External partner updating assigned orders",
        "permissions": {"view_projects", "view_tickets", "update_work_order", "fulfil_service_order"},
    },
    "resident_owner": {
        "name": "Resident Owner (occupier)", "scope": "unit", "shell": "resident",
        "description": "Owner living in the unit",
        "permissions": _RESIDENT_OWNER,
    },
    "non_resident_owner": {
        "name": "Non-resident Owner", "scope": "unit", "shell": "resident",
        "description": "Owner not living in the unit: billing, documents, tenant approval",
        # No household/gate operations (and no household-private data of an occupying tenant) unless granted.
        "permissions": {"view_projects", "view_tickets", "create_ticket", "manage_documents",
                        "create_concierge_request", "view_community", "vote_poll", "rsvp_event", "report_incident",
                        "view_dues", "pay_dues", "access_ai_command_center"} | _HOMEOWNER_FACTOR,
    },
    "tenant": {
        "name": "Tenant", "scope": "unit", "shell": "resident",
        "description": "Tenant; effective rights limited by the owner's grant",
        "permissions": _RESIDENT_OWNER,
    },
    "household_member": {
        "name": "Household Member", "scope": "unit", "shell": "resident",
        "description": "Family member; effective rights are what the primary resident delegates",
        "permissions": set(DELEGABLE_PERMISSIONS),
    },
    "auditor": {
        "name": "Read-Only Auditor", "scope": "company", "shell": "owner",
        "description": "Read-only access to records and audit logs",
        "permissions": {"view_projects", "view_units", "view_audit_logs", "view_tickets", "view_assets",
                        "view_defects", "view_community", "view_dues", "view_collections", "view_reports"},
    },
}

for _key, _role in ROLES.items():
    unknown = set(_role["permissions"]) - _ALL
    assert not unknown, f"Role {_key} references unknown permissions {unknown}"
