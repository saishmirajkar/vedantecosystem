import { Link } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import { useList } from "@/lib/data";
import { Card, DataTable } from "@/components/ui";
import { OperationsBoard } from "@/features/dashboard/OperationsBoard";

export default function ManagerDashboard() {
  const { projectId, can } = useAuth();
  const breached = useList("srs", "/service-requests", { project_id: projectId, breached: true, page_size: 10 }, { enabled: can("view_tickets") });
  const approvals = useList("approvals", "/approvals", { status: "pending", project_id: projectId }, { enabled: can("view_approvals") });
  return (
    <div className="space-y-5">
      <OperationsBoard base="/m" />
      <div className="grid gap-4 lg:grid-cols-2">
        {can("view_tickets") && <Card title="SLA breached requests" actions={<Link className="text-[13px] font-medium underline underline-offset-4 hover:text-soft" to="/m/requests">All requests</Link>}>
          <DataTable rows={breached.rows} empty="No breached requests. 🎉" columns={[{ key: "number", label: "Number" }, { key: "unit_number", label: "Unit" },
            { key: "title", label: "Title" }, { key: "status", label: "Status" }]} />
        </Card>}
        {can("view_approvals") && <Card title="Pending approvals" actions={<Link className="text-[13px] font-medium underline underline-offset-4 hover:text-soft" to="/m/approvals">Review</Link>}>
          <DataTable rows={approvals.rows} empty="Nothing waiting." columns={[{ key: "title", label: "Action" }, { key: "amount", label: "Amount" },
            { key: "requested_by_name", label: "Requested by" }]} />
        </Card>}
      </div>
    </div>
  );
}
