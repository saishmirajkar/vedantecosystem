import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AuthContext, type AuthState, type Me } from "@/lib/auth";
import { setLocale } from "@/lib/format";
import { notificationTarget } from "@/lib/links";
import {
  ApprovalRows, approvalSummary, decisionBody, myPendingApprovals, OwnerApprovalsCard, type PendingApproval,
} from "./OwnerApprovals";

setLocale({ currency: "INR", locale: "en-IN", timezone: "Asia/Kolkata" });

const OWNER = "user-owner";
const tenantRequest: PendingApproval = {
  id: "ap-1", title: "Tenant onboarding for A-0202", action_type: "tenancy.activate", status: "pending",
  params: { tenancy_id: "t-1", tenant_name: "Kunal Shah", unit_number: "A-0202", lease_start: "2026-12-18", permissions: [] },
  params_hash: "abc123", approver_user_id: OWNER, requested_by_name: "Manish Facility", expires_at: null,
};
const forSomeoneElse: PendingApproval = { ...tenantRequest, id: "ap-2", approver_user_id: "user-other" };
const staffApproval: PendingApproval = { ...tenantRequest, id: "ap-3", approver_user_id: null };
const decided: PendingApproval = { ...tenantRequest, id: "ap-4", status: "executed" };

/** Render the whole card for a signed-in user with the approvals list already loaded. */
function renderCard(rows: PendingApproval[], userId = OWNER): string {
  const qc = new QueryClient();
  qc.setQueryData(["approvals-mine", "/approvals", { status: "pending", page_size: 50 }],
    { items: rows, total: rows.length, page: 1, page_size: 50 });
  const auth = { me: { id: userId, full_name: "Meera Joshi" } as Me, can: () => true } as unknown as AuthState;
  return renderToStaticMarkup(
    <QueryClientProvider client={qc}><AuthContext.Provider value={auth}><OwnerApprovalsCard /></AuthContext.Provider></QueryClientProvider>);
}

describe("Waiting for your approval card", () => {
  it("keeps only pending requests that name this person as the approver", () => {
    const rows = [tenantRequest, forSomeoneElse, staffApproval, decided];
    expect(myPendingApprovals(rows, OWNER).map((a) => a.id)).toEqual(["ap-1"]);
    expect(myPendingApprovals(rows, undefined)).toEqual([]);
    expect(myPendingApprovals(undefined, OWNER)).toEqual([]);
  });

  it("shows the tenant, lease start and who asked", () => {
    expect(approvalSummary(tenantRequest)).toBe("Kunal Shah · lease from 18 Dec 2026 · requested by Manish Facility");
    const html = renderToStaticMarkup(<ApprovalRows rows={[tenantRequest]} busy={false} onDecide={() => undefined} />);
    expect(html).toContain("Tenant onboarding for A-0202");
    expect(html).toContain("Kunal Shah");
    expect(html).toContain(">Approve</button>");
    expect(html).toContain(">Reject</button>");
  });

  it("sends the note and the parameters hash the person saw", () => {
    expect(decisionBody(tenantRequest, "  fine by me ")).toEqual({ note: "fine by me", params_hash: "abc123" });
    expect(decisionBody(tenantRequest, "")).toEqual({ note: null, params_hash: "abc123" });
  });

  it("renders on Home for the named approver and hides when nothing is waiting", () => {
    const html = renderCard([tenantRequest, forSomeoneElse]);
    expect(html).toContain("Waiting for your approval");
    expect(html).toContain("1 waiting");
    expect(html.match(/data-approval=/g)).toHaveLength(1);
    expect(renderCard([forSomeoneElse, staffApproval])).toBe("");
    expect(renderCard([])).toBe("");
  });
});

describe("notification links follow the shell", () => {
  it("sends approvals to the resident Home card or the staff Approvals page", () => {
    expect(notificationTarget("/approvals/ap-1", "resident")).toBe("/r");
    expect(notificationTarget("/approvals/ap-1", "manager")).toBe("/m/approvals");
    expect(notificationTarget("/approvals/ap-1", "owner")).toBe("/o/approvals");
    expect(notificationTarget("/approvals/ap-1", "gate")).toBeNull();
  });
  it("maps other links to existing pages, and leaves unknown ones unlinked", () => {
    expect(notificationTarget("/tickets/1", "resident")).toBe("/r/requests");
    expect(notificationTarget("/tickets/1", "manager")).toBe("/m/requests");
    expect(notificationTarget("/jobs/1", "technician")).toBe("/t");
    expect(notificationTarget("/desk/concierge/1", "desk")).toBe("/d");
    expect(notificationTarget("/concierge/1", "resident")).toBe("/r/concierge");
    expect(notificationTarget("/approvalsx/1", "manager")).toBeNull();
    expect(notificationTarget("/something/else", "resident")).toBeNull();
    expect(notificationTarget(null, "resident")).toBeNull();
  });
});
