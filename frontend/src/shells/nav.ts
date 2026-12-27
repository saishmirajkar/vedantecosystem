import { BarChart3, Bell, Bot, Building2, CalendarDays, CheckSquare, ClipboardList, ConciergeBell, CreditCard, FileText,
  Gavel, Hammer, Home, Landmark, MessageSquareWarning, PackageCheck, Scale, ShieldCheck, Umbrella, Wrench, type LucideIcon } from "lucide-react";
import type { Shell } from "@/lib/auth";

export interface NavItem { to: string; label: string; icon: LucideIcon; perm?: string }

/** Navigation per shell (property factor edition). perm hides an entry the user has no permission for (the API enforces
 * it regardless). Residential modules (community, services, household, concierge) stay in the backend but are not offered. */
export const NAV: Record<Shell, NavItem[]> = {
  resident: [
    { to: "/r", label: "Home", icon: Home },
    { to: "/r/requests", label: "Repairs", icon: Wrench },
    { to: "/r/development", label: "Development", icon: Building2, perm: "view_factor_info" },
    { to: "/r/billing", label: "Account", icon: CreditCard },
    { to: "/r/insurance", label: "Insurance", icon: Umbrella, perm: "view_factor_info" },
    { to: "/r/complaints", label: "Complaints", icon: MessageSquareWarning, perm: "raise_complaint" },
    { to: "/r/ai", label: "AI assistant", icon: Bot, perm: "access_ai_command_center" },
  ],
  manager: [
    { to: "/m", label: "Dashboard", icon: BarChart3 },
    { to: "/m/requests", label: "Repairs", icon: Wrench, perm: "view_tickets" },
    { to: "/m/work-orders", label: "Jobs", icon: ClipboardList, perm: "view_tickets" },
    { to: "/m/quotes", label: "Quotes & contractors", icon: Hammer, perm: "manage_quotes" },
    { to: "/m/finance", label: "Finance", icon: Landmark, perm: "view_factor_info" },
    { to: "/m/billing", label: "Fee collection", icon: CreditCard, perm: "view_collections" },
    { to: "/m/insurance", label: "Insurance", icon: Umbrella, perm: "manage_insurance" },
    { to: "/m/complaints", label: "Complaints", icon: MessageSquareWarning, perm: "manage_complaints" },
    { to: "/m/development", label: "Development & deeds", icon: Scale, perm: "view_factor_info" },
    { to: "/m/ai-decisions", label: "AI decisions", icon: Gavel, perm: "view_ai_decisions" },
    { to: "/m/approvals", label: "Approvals", icon: CheckSquare, perm: "view_approvals" },
    { to: "/m/ai", label: "AI Command Center", icon: Bot, perm: "access_ai_command_center" },
  ],
  owner: [
    { to: "/o", label: "Portfolio", icon: BarChart3 },
    { to: "/o/ai-decisions", label: "AI decisions", icon: Gavel, perm: "view_ai_decisions" },
    { to: "/o/approvals", label: "Approvals", icon: CheckSquare, perm: "view_approvals" },
    { to: "/o/development", label: "Development", icon: Scale, perm: "view_factor_info" },
    { to: "/o/ai", label: "AI Command Center", icon: Bot, perm: "access_ai_command_center" },
  ],
  technician: [
    { to: "/t", label: "My jobs", icon: Wrench },
    { to: "/t/ai", label: "AI assistant", icon: Bot, perm: "access_ai_command_center" },
  ],
  contractor: [
    { to: "/c", label: "Quotations", icon: FileText },
    { to: "/c/jobs", label: "Jobs", icon: Wrench },
    { to: "/c/invoices", label: "Invoices", icon: CreditCard },
  ],
  gate: [
    { to: "/g", label: "Gate", icon: ShieldCheck },
    { to: "/g/log", label: "Entry log", icon: CalendarDays },
  ],
  desk: [
    { to: "/d", label: "Concierge queue", icon: ConciergeBell },
    { to: "/d/services", label: "Day sheet", icon: PackageCheck, perm: "fulfil_service_order" },
    { to: "/d/ai", label: "AI assistant", icon: Bot, perm: "access_ai_command_center" },
  ],
};

export const SHELL_HOME: Record<Shell, string> = {
  resident: "/r", manager: "/m", owner: "/o", technician: "/t", gate: "/g", desk: "/d", contractor: "/c",
};

export const SHELL_LABEL: Record<Shell, string> = {
  resident: "Homeowner", manager: "Property manager", owner: "Factor director", technician: "Technician", gate: "Gate",
  desk: "Service desk", contractor: "Contractor",
};

export const NotificationsIcon = Bell;
