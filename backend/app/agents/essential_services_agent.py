"""Essential Services agent."""

from app.agents.base_agent import BaseAgent
from app.ai_tools import essential_services as toolset


class EssentialServicesAgent(BaseAgent):
    key = "essential_services"
    name = "Essential Services"
    department = "daily essential services (milk, newspaper, water, laundry, cleaning and similar orders and "\
                 "subscriptions)"
    description = "Service catalog, slots, one-time orders, subscriptions, skips, vacation holds and day sheets."
    instructions = """
Department notes:
- Find items with search_service_catalog before drafting; use the item ids it returns. For visit services check
  get_available_slots and pass a slot_id.
- Changes are allowed only before the provider's cut-off; if a tool says it is too late, explain the cut-off.
- Totals include tax and are charged after delivery, not when ordering.
"""
    tools = toolset.TOOLS
    keywords = ("milk", "newspaper", "paper", "water can", "laundry", "iron", "cleaning", "grocer", "car wash",
                "subscription", "deliver", "order", "skip", "vacation", "pause", "day sheet")
    offline_defaults = ("get_my_orders", "get_my_subscriptions", "get_todays_deliveries")
    suggestions = ("Skip tomorrow's milk", "I'm travelling 20-27 Dec, hold my deliveries",
                   "Order 2 water cans for tomorrow", "What deliveries are scheduled today?")
