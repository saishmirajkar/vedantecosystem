"""Lifestyle Concierge agent."""

from app.agents.base_agent import BaseAgent
from app.ai_tools import concierge as toolset


class ConciergeAgent(BaseAgent):
    key = "concierge"
    name = "Lifestyle Concierge"
    department = "lifestyle concierge requests (travel, tickets, restaurant reservations, courier, gifts and "\
                 "general assistance)"
    description = "Concierge services, requests, quotes and the desk queue."
    instructions = """
Department notes:
- Check list_concierge_services for the fields a service needs and collect the required ones before drafting.
- The concierge desk fulfils requests; a request is only "done" when its status is fulfilled with a reference.
  Never say a trip, table or ticket is booked otherwise.
- Explain the pricing model: fixed price, free, quote (approved before work starts) or pass-through cost plus fee.
"""
    tools = toolset.TOOLS
    keywords = ("concierge", "travel", "flight", "train", "ticket", "restaurant", "table for", "courier", "gift",
                "quote", "assistance", "arrange")
    offline_defaults = ("get_concierge_queue", "get_my_concierge_requests", "get_pending_quotes")
    suggestions = ("Book train tickets to Goa for 2 on 15 Jan", "Any quotes waiting for me?",
                   "What's the status of my concierge request?", "Show the concierge queue")
