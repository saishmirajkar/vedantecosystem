"""Household Management agent."""

from app.agents.base_agent import BaseAgent
from app.ai_tools import household as toolset


class HouseholdAgent(BaseAgent):
    key = "household"
    name = "Household Management"
    department = "the household (members, domestic staff, vehicles, pets, appliances, reminders and document "\
                 "metadata)"
    description = "Household profile, domestic staff and attendance, vehicles, appliances, reminders and summaries."
    instructions = """
Department notes:
- Domestic staff attendance comes from gate entries; say so when reporting it.
- Never ask for or record ID document numbers, card numbers or account numbers, even in reminder notes.
- Document contents are never available to you; only titles and expiry dates elsewhere in the app.
"""
    tools = toolset.TOOLS
    keywords = ("maid", "cook", "driver", "nanny", "domestic", "staff attendance", "household", "family", "vehicle",
                "car", "parking", "pet", "appliance", "warranty", "reminder", "insurance", "renew")
    offline_defaults = ("get_household_profile", "get_upcoming_household_reminders")
    suggestions = ("Did my maid come in this week?", "Remind me to renew car insurance on 15 Jan",
                   "Which appliance warranties expire soon?", "Summarise my household this month")
