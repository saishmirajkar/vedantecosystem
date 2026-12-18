/** Notification links come from the server as shell-neutral paths ("/approvals/<id>", "/tickets/<id>"). Each shell
 *  shows that thing on a different page, or not at all; map a link to the page in the current shell, or null when
 *  this shell has no page for it (the notification is then shown without a link). */
import type { Shell } from "./auth";

type Targets = Partial<Record<Shell, string>>;

const COMMUNITY: Targets = { resident: "/r/community", manager: "/m/community" };

const ROUTES: [prefix: string, targets: Targets][] = [
  // Owners decide tenant requests on their Home page; staff on the Approvals page.
  ["/approvals", { resident: "/r", manager: "/m/approvals", owner: "/o/approvals" }],
  ["/tickets", { resident: "/r/requests", manager: "/m/requests" }],
  ["/work-orders", { manager: "/m/work-orders" }],
  ["/jobs", { technician: "/t", manager: "/m/work-orders" }],
  ["/billing", { resident: "/r/billing", manager: "/m/billing" }],
  ["/notices", COMMUNITY], ["/polls", COMMUNITY], ["/events", COMMUNITY], ["/bookings", COMMUNITY],
  ["/incidents", COMMUNITY],
  ["/visitors", { resident: "/r", gate: "/g" }],
  ["/household", { resident: "/r/household" }],
  ["/desk/concierge", { desk: "/d", manager: "/m/concierge" }],
  ["/concierge", { resident: "/r/concierge", manager: "/m/concierge", desk: "/d" }],
  ["/services", { resident: "/r/services", manager: "/m/services", desk: "/d/services" }],
];

export function notificationTarget(link: string | null | undefined, shell: Shell | null | undefined): string | null {
  if (!link || !shell) return null;
  const path = link.split(/[?#]/)[0] ?? "";
  const hit = ROUTES.find(([prefix]) => path === prefix || path.startsWith(`${prefix}/`));
  return hit?.[1][shell] ?? null;
}
