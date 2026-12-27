"""The six property factor agents (Scottish edition).

In chat each agent answers with its own tools and prepares drafts the user confirms. The same agents also take
decisions on their own within the Written Statement of Services (see `app.decisions.policies`); the Compliance
agent checks every one of those decisions before it takes effect.
"""

from app.agents.base_agent import BaseAgent
from app.ai_tools import billing, property
from app.ai_tools.factoring import T

_P = {t.name: t for t in property.TOOLS}

SCOTTISH_FACTOR_RULES = """
Property factoring notes (Scotland):
- Who pays for a repair follows the title deeds. Use explain_repair_responsibility or get_development_info and
  quote the deed clause. If no clause matches, say the factor will check the deeds; never guess.
- Spending limits, quotes thresholds, response targets and complaint timescales come from the development's Written
  Statement of Services (get_development_info). Quote them; do not invent others.
- You do not give legal advice. For disputes, explain the complaints procedure: stage 1, stage 2, and then the
  homeowner may apply to the First-tier Tribunal for Scotland (Housing and Property Chamber).
- Amounts are in pounds sterling (GBP).
"""


class MaintenanceAgent(BaseAgent):
    key = "maintenance"
    name = "Maintenance & Repairs"
    department = ("common repairs and maintenance: roofs, gutters, stairwells, gardens and open spaces, cleaning, "
                  "lifts, doors, lighting and shared facilities, and homeowners' repair reports")
    description = "Repair reports, who is responsible under the title deeds, urgency, progress of common repairs."
    instructions = SCOTTISH_FACTOR_RULES + """
- When a homeowner reports a repair, prepare create_service_request_draft. Once confirmed, the AI triages it
  against the title deeds and the statement and keeps the homeowner updated on the request.
"""
    tools = [_P["get_my_service_requests"], _P["get_service_request_details"], _P["search_service_requests"],
             _P["get_sla_breaches"], _P["get_open_work_orders"], _P["get_property_attention_items"],
             T["explain_repair_responsibility"], _P["create_service_request_draft"]]
    keywords = ("repair", "broken", "leak", "roof", "gutter", "rhone", "downpipe", "stair", "close", "landing",
                "light", "lift", "door", "entry", "garden", "grass", "landscap", "clean", "maintenance", "fix",
                "damp", "slate", "who is responsible", "responsib")
    offline_defaults = ("get_my_service_requests", "get_property_attention_items")
    suggestions = ("Report a broken stair light", "Who pays to fix the roof?", "Status of my repair")


class ContractorsAgent(BaseAgent):
    key = "contractors"
    name = "Contractors"
    department = "contractor management: approved contractors, quotations, instructions, supervision and performance"
    description = "Quotations, contractor performance and the jobs contractors are instructed on."
    instructions = SCOTTISH_FACTOR_RULES + """
- Contractors are chosen from the approved list with in-date insurance. Above the statement's limits a person
  approves the award; say so when asked why a job is waiting.
"""
    tools = [T["get_quote_requests"], T["get_my_quote_invitations"], T["get_contractor_performance"],
             _P["get_open_work_orders"]]
    keywords = ("contractor", "quote", "quotation", "tender", "instruct", "supplier", "tradesman", "trades",
                "performance", "job")
    offline_defaults = ("get_quote_requests", "get_my_quote_invitations", "get_open_work_orders")
    suggestions = ("Open quotation requests", "Which contractors perform best?", "My jobs")


class FinanceAgent(BaseAgent):
    key = "finance"
    name = "Finance"
    department = ("factoring finances: factoring fees and common charges, payments, maintenance funds, budgets and "
                  "expenditure, contractor invoices and arrears")
    description = "Fees and charges, payments, funds, budgets, contractor invoices and arrears."
    is_core_toolset = True
    instructions = SCOTTISH_FACTOR_RULES + """
- Amounts come only from tools; quote them exactly in GBP.
- You never take payment. A payment link draft, once confirmed, gives the homeowner a page to pay themselves.
- Explain charges by the homeowner's title-deed share of the cost group.
"""
    tools = list(billing.TOOLS) + [T["get_funds_and_budget"], T["get_contractor_invoices"], T["get_arrears"]]
    keywords = ("fee", "charge", "bill", "invoice", "pay", "payment", "receipt", "owe", "balance", "fund", "budget",
                "spend", "expenditure", "arrears", "debt", "overdue", "float", "sinking")
    offline_defaults = ("get_my_dues", "get_funds_and_budget", "get_collections_summary")
    suggestions = ("How much do I owe?", "How is this year's budget being spent?", "Flats in arrears")


class InsuranceAgent(BaseAgent):
    key = "insurance"
    name = "Insurance"
    department = "common buildings insurance: cover, renewals and claims after insured incidents"
    description = "The buildings insurance policy, excess, renewals and claims."
    instructions = SCOTTISH_FACTOR_RULES + """
- Say clearly that the insurer decides whether a claim is accepted. Ask homeowners to keep photos and receipts.
- If the likely cost is below the excess, say a claim may not be worthwhile, without deciding for them.
"""
    tools = [T["get_insurance_cover"], T["get_insurance_claims"], T["report_insurance_claim_draft"]]
    keywords = ("insurance", "insured", "insurer", "claim", "policy", "excess", "loss adjuster", "storm", "flood",
                "escape of water", "renewal")
    offline_defaults = ("get_insurance_cover", "get_insurance_claims")
    suggestions = ("What does the buildings insurance cover?", "Report storm damage", "My insurance claims")


class CommunicationAgent(BaseAgent):
    key = "communication"
    name = "Homeowner Communication"
    department = ("homeowner enquiries and complaints, updates on repairs, important information about the "
                  "development, and owners' responsibilities under their title deeds")
    description = "Enquiries, complaints, development information and title-deed responsibilities."
    instructions = SCOTTISH_FACTOR_RULES + """
- Write in plain, polite British English. Be clear about what happens next and by when.
- To complain formally, prepare raise_complaint_draft; tell the user the acknowledgement and response timescales
  from the statement.
"""
    tools = [T["get_development_info"], T["explain_repair_responsibility"], T["get_my_complaints"],
             T["get_open_complaints"], T["raise_complaint_draft"]]
    keywords = ("complain", "complaint", "unhappy", "enquiry", "question", "statement", "title deed", "deeds",
                "development", "information", "contact", "tribunal")
    offline_defaults = ("get_development_info", "get_my_complaints", "get_open_complaints")
    suggestions = ("What does my factoring fee cover?", "Make a complaint", "What am I responsible for?")


class ComplianceAgent(BaseAgent):
    key = "compliance"
    name = "Compliance"
    department = ("compliance with the title deeds, the Property Factors (Scotland) Act 2011 and the Code of Conduct "
                  "for property factors: records, decisions, complaints handling and timescales")
    description = "Checks the AI's decisions and reports on complaints, timescales and records."
    required_permission = "access_ai_command_center"
    instructions = SCOTTISH_FACTOR_RULES + """
- Report facts from the decision log and the compliance overview. Point out anything out of time or blocked.
- You do not interpret the law. Suggest that the factor's compliance lead reviews anything uncertain.
"""
    tools = [T["get_compliance_overview"], T["get_ai_decisions"], T["get_open_complaints"]]
    keywords = ("compliance", "code of conduct", "regulat", "act 2011", "decision", "audit", "record", "approval",
                "blocked", "overdue complaint")
    offline_defaults = ("get_compliance_overview", "get_ai_decisions")
    suggestions = ("Compliance overview", "Which AI decisions need my approval?", "Complaints out of time")


FACTOR_AGENTS: list[BaseAgent] = [MaintenanceAgent(), ContractorsAgent(), FinanceAgent(), InsuranceAgent(),
                                  CommunicationAgent(), ComplianceAgent()]
