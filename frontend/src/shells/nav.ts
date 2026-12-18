import { BarChart3, Bell, Bot, Building2, CalendarDays, CheckSquare, ClipboardList, ConciergeBell, CreditCard,
  DoorOpen, HardHat, Home, PackageCheck, ShieldCheck, ShoppingBasket, Users, Wrench, type LucideIcon } from "lucide-react";
import type { Shell } from "@/lib/auth";

export interface NavItem { to: string; label: string; icon: LucideIcon; perm?: string }

/** Navigation per shell. perm hides an entry the user has no permission for (the API enforces it regardless). */
export const NAV: Record<Shell, NavItem[]> = {
  resident: [
    { to: "/r", label: "Home", icon: Home },
    { to: "/r/requests", label: "Requests", icon: Wrench },
    { to: "/r/community", label: "Community", icon: Users },
    { to: "/r/services", label: "Services", icon: ShoppingBasket },
    { to: "/r/household", label: "Household", icon: Building2, perm: "view_household" },
    { to: "/r/concierge", label: "Concierge", icon: ConciergeBell },
    { to: "/r/billing", label: "Dues", icon: CreditCard },
    { to: "/r/ai", label: "AI assistant", icon: Bot, perm: "access_ai_command_center" },
  ],
  manager: [
    { to: "/m", label: "Dashboard", icon: BarChart3 },
    { to: "/m/requests", label: "Requests", icon: Wrench, perm: "view_tickets" },
    { to: "/m/work-orders", label: "Work orders", icon: ClipboardList, perm: "view_tickets" },
    { to: "/m/residents", label: "Residents", icon: DoorOpen, perm: "view_residents" },
    { to: "/m/team", label: "Team & vendors", icon: HardHat, perm: "manage_vendors" },
    { to: "/m/community", label: "Community", icon: Users },
    { to: "/m/services", label: "Day sheet", icon: PackageCheck, perm: "fulfil_service_order" },
    { to: "/m/concierge", label: "Concierge", icon: ConciergeBell, perm: "fulfil_concierge_request" },
    { to: "/m/billing", label: "Collections", icon: CreditCard, perm: "view_collections" },
    { to: "/m/approvals", label: "Approvals", icon: CheckSquare, perm: "view_approvals" },
    { to: "/m/ai", label: "AI Command Center", icon: Bot, perm: "access_ai_command_center" },
  ],
  owner: [
    { to: "/o", label: "Portfolio", icon: BarChart3 },
    { to: "/o/approvals", label: "Approvals", icon: CheckSquare, perm: "view_approvals" },
    { to: "/o/ai", label: "AI Command Center", icon: Bot, perm: "access_ai_command_center" },
  ],
  technician: [
    { to: "/t", label: "My jobs", icon: Wrench },
    { to: "/t/ai", label: "AI assistant", icon: Bot, perm: "access_ai_command_center" },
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
  resident: "/r", manager: "/m", owner: "/o", technician: "/t", gate: "/g", desk: "/d",
};

export const SHELL_LABEL: Record<Shell, string> = {
  resident: "Resident", manager: "Manager", owner: "Owner", technician: "Technician", gate: "Gate", desk: "Service desk",
};

export const NotificationsIcon = Bell;
