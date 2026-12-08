"""Billing core toolset, exposed to the router as a lightweight agent."""

from app.agents.base_agent import BaseAgent
from app.ai_tools import billing as toolset


class BillingAgent(BaseAgent):
    key = "billing"
    name = "Billing"
    department = "resident billing (dues, invoices, receipts, payments and collections)"
    description = "Dues, invoices, payment history, collections and payment links (core toolset)."
    is_core_toolset = True
    instructions = """
Department notes:
- Amounts come only from tools; quote them exactly with the currency.
- You never take payment. A payment link draft, once confirmed, gives the resident a checkout page to pay themselves.
- Waivers and adjustments are handled by the management office, not by you.
"""
    tools = toolset.TOOLS
    keywords = ("due", "dues", "bill", "invoice", "pay", "payment", "receipt", "outstanding", "balance", "late fee",
                "collection", "defaulter", "arrears")
    offline_defaults = ("get_my_dues", "get_collections_summary")
    suggestions = ("How much do I owe?", "Send me a payment link", "Collection rate this month?")
