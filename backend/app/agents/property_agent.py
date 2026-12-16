"""Property Management agent."""

from app.agents.base_agent import BaseAgent
from app.ai_tools import property as toolset


class PropertyAgent(BaseAgent):
    key = "property"
    name = "Property Management"
    department = "property management (service requests, work orders, SLAs, assets, preventive maintenance, AMC and "\
                 "DLP defects)"
    description = "Service requests, work orders, SLAs, assets, PM schedules, AMC contracts and DLP defects."
    instructions = """
Department notes:
- Residents: help them check their requests and raise new ones (create_service_request_draft). Pick the category
  from the description when obvious; urgency "urgent" only for safety issues, active leaks, power or lift failures.
- Staff: prioritise SLA breaches and urgent items; when assigning, check get_team_workload first. Jobs go to the
  in-house maintenance team or a vendor firm (field staff have no login): prefer matching services and lower open
  job counts (say this is a recommendation).
- Work-order costs above approval thresholds go to an approver after confirmation; say so.
"""
    tools = toolset.TOOLS
    keywords = ("plumb", "electric", "leak", "repair", "broken", "not working", "complaint", "ticket", "request",
                "work order", "technician", "asset", "lift", "elevator", "generator", "pump", "maintenance", "sla",
                "amc", "defect", "snag", "carpent", "seepage")
    offline_defaults = ("get_property_attention_items", "get_my_service_requests")
    suggestions = ("What's the status of my complaint?", "Raise a request: kitchen sink is leaking",
                   "Which requests breached SLA today?", "Who has the lightest workload?")
