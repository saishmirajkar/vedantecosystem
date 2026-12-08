import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, PageHeader, Select } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

export default function WorkOrders() {
  const { projectId, can } = useAuth();
  const [status, setStatus] = useState("");
  const list = useList("wos", "/work-orders", { project_id: projectId, status: status || undefined, page_size: 100 });
  const staff = useList<{ user_id: string; full_name: string; staff_type: string; open_jobs: number }>("staff", "/staff", { project_id: projectId });
  const techs = (staff.rows ?? []).filter((s) => s.staff_type === "technician");
  const act = useAct();
  const actions = (w: Row) => {
    const id = String(w.id);
    return (
      <div className="flex flex-wrap gap-1">
        {can("assign_work_order") && ["open", "assigned", "paused"].includes(String(w.status)) && (
          <Select aria-label="Reassign" className="w-40 py-1" value="" placeholder="Assign…"
            onChange={(e) => e.target.value && act.run(() => post(`/work-orders/${id}/assign`, { assignee_user_id: e.target.value }), "Assigned")}
            options={techs.map((t) => ({ value: t.user_id, label: `${t.full_name} (${t.open_jobs})` }))} />
        )}
        {can("close_work_order") && w.status === "completed" && <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/work-orders/${id}/close`, {}), "Closed")}>Close</Button>}
        {!["completed", "closed", "cancelled"].includes(String(w.status)) && can("assign_work_order") &&
          <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/work-orders/${id}/cancel`, {}), "Cancelled")}>Cancel</Button>}
      </div>
    );
  };
  return (
    <div>
      <PageHeader title="Work orders" subtitle="Reactive, preventive and inspection work across the project." />
      <div className="mb-3 flex gap-2">
        <Select value={status} placeholder="All statuses" onChange={(e) => setStatus(e.target.value)} className="w-48"
          options={["pending_approval", "open", "assigned", "in_progress", "paused", "completed", "closed", "cancelled"].map((s) => ({ value: s, label: humanize(s) }))} />
      </div>
      <Feedback error={act.error} notice={act.notice} />
      <Card>
        <DataTable rows={list.rows} empty="No work orders."
          columns={[{ key: "number", label: "WO" }, { key: "title", label: "Title" }, { key: "source", label: "Source" },
            { key: "unit_number", label: "Unit / asset", render: (w) => String(w.unit_number ?? w.asset_name ?? "—") },
            { key: "assignee_name", label: "Assignee" }, { key: "priority", label: "Priority" }, { key: "estimated_cost", label: "Est. cost" },
            { key: "status", label: "Status" }, { key: "x", label: "", render: actions }]} />
      </Card>
    </div>
  );
}
