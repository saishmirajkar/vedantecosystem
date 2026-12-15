import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { dateTime, humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Field, Input, Modal, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { RequestProgress, type Progress } from "@/features/requests/Progress";
import { parseAssignee, useAssignees, VendorSteps } from "@/features/requests/WorkOrderTools";

// Mirrors the server's transition rules; the server re-checks every action. "Hold" needs a note.
const NEXT: Record<string, string[]> = {
  open: ["acknowledge", "cancel"], reopened: ["acknowledge", "hold", "resolve", "cancel"],
  acknowledged: ["hold", "resolve", "cancel"], assigned: ["hold", "resolve", "cancel"], scheduled: ["hold", "resolve", "cancel"],
  in_progress: ["hold", "resolve"], on_hold: ["resume", "cancel"], resolved: ["reopen"], closed: ["reopen"],
};

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const sr = useGet<Row & { comments: Row[]; work_orders: Row[]; progress: Progress }>("sr", `/service-requests/${id}`);
  const techs = useList<{ user_id: string; name: string; open_jobs: number; skill_match: boolean }>("techs", `/service-requests/${id}/technicians`);
  const { options: everyone } = useAssignees();
  const vendorOptions = everyone.filter((o) => o.value.startsWith("v:"));
  const act = useAct();
  const [note, setNote] = useState("");
  const [internal, setInternal] = useState(true);
  const [wo, setWo] = useState({ title: "", assignee: "", estimated_cost: "0" });
  const d = sr.data;
  return (
    <Modal wide open onClose={onClose} title={d ? `${String(d.number)} · ${String(d.title)}` : "Request"}>
      {d && <>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={String(d.status)} /><Badge>{humanize(String(d.priority))}</Badge>
          {d.resolution_breached ? <Badge tone="red">SLA breached</Badge> : null}
          {d.is_dlp_defect ? <Badge tone="violet">DLP defect</Badge> : null}
        </div>
        <p className="text-sm text-slate-600">Unit {String(d.unit_number ?? "common area")} · {String(d.category_name ?? "")} · resolve by {dateTime(String(d.resolution_due_at ?? ""))}</p>
        <p className="text-sm">{String(d.description)}</p>
        <div className="flex flex-wrap gap-2">
          {(NEXT[String(d.status)] ?? []).map((a) => (
            <Button key={a} size="sm" variant={a === "cancel" ? "ghost" : "secondary"} loading={act.pending}
              onClick={() => act.run(() => post(`/service-requests/${id}/transition`, { action: a, note: note || null }), `${humanize(a)}: done`)}>{humanize(a)}</Button>
          ))}
        </div>
        <Card title="What the resident sees"><RequestProgress progress={d.progress} compact /></Card>
        <Card title="Work orders">
          <DataTable rows={d.work_orders} empty="No work orders yet." columns={[{ key: "number", label: "WO" },
            { key: "assignee_name", label: "Assigned to", render: (w) => String(w.vendor_name ?? w.assignee_name ?? "—") },
            { key: "status", label: "Status" },
            { key: "x", label: "", render: (w) => <div className="flex flex-wrap gap-1"><VendorSteps w={w} /></div> }]} />
          {!["resolved", "closed", "cancelled"].includes(String(d.status)) && (
            <div className="mt-3 grid gap-2 sm:grid-cols-3">
              <Input placeholder="Work to do" value={wo.title} onChange={(e) => setWo({ ...wo, title: e.target.value })} />
              <Select value={wo.assignee} placeholder="Assign technician or vendor" onChange={(e) => setWo({ ...wo, assignee: e.target.value })}
                options={[...(techs.rows ?? []).map((t) => ({ value: `u:${t.user_id}`, label: `${t.name}${t.skill_match ? " ★" : ""} · technician (${t.open_jobs} open)` })),
                  ...vendorOptions]} />
              <Input type="number" min={0} placeholder="Estimated cost" value={wo.estimated_cost} onChange={(e) => setWo({ ...wo, estimated_cost: e.target.value })} />
              <Button size="sm" disabled={!wo.title} className="sm:col-span-3" onClick={() => act.run(async () => {
                const r = await post<Row>("/work-orders", { service_request_id: id, title: wo.title, ...parseAssignee(wo.assignee), estimated_cost: wo.estimated_cost || "0" }, true);
                setWo({ title: "", assignee: "", estimated_cost: "0" });
                return r;
              }, "Work order created (high-cost work goes to approval first)")}>Create work order</Button>
            </div>
          )}
        </Card>
        <div className="space-y-2">{d.comments.map((c) => (
          <div key={String(c.id)} className={`rounded-[14px] p-3 text-sm ${c.is_internal ? "bg-amber-50" : "bg-white"}`}>
            <p className="text-xs text-slate-500">{String(c.author_name ?? "")} · {dateTime(String(c.created_at))}{c.is_internal ? " · internal" : ""}</p>
            <p>{String(c.body)}</p></div>))}</div>
        <Field label="Note / comment"><Textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /> Internal only</label>
          <Button size="sm" variant="secondary" disabled={!note} onClick={() => act.run(async () => {
            await post(`/service-requests/${id}/comments`, { body: note, is_internal: internal }); setNote(""); }, "Comment added")}>Add comment</Button>
        </div>
        <Feedback error={act.error} notice={act.notice} />
      </>}
    </Modal>
  );
}

export default function ManagerRequests() {
  const { projectId } = useAuth();
  const [status, setStatus] = useState("");
  const [breached, setBreached] = useState(false);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const list = useList("srs", "/service-requests", { project_id: projectId, status: status || undefined, breached: breached || undefined, q: q || undefined, page_size: 100 });
  return (
    <div>
      <PageHeader title="Service requests" subtitle="Triage, assign and track every resident complaint against its SLA." />
      <div className="mb-3 flex flex-wrap items-end gap-2">
        <Input placeholder="Search number, title, unit" value={q} onChange={(e) => setQ(e.target.value)} className="w-64" />
        <Select value={status} placeholder="All statuses" onChange={(e) => setStatus(e.target.value)} className="w-44"
          options={["open", "reopened", "acknowledged", "assigned", "scheduled", "in_progress", "on_hold", "resolved", "closed", "cancelled"].map((s) => ({ value: s, label: humanize(s) }))} />
        <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={breached} onChange={(e) => setBreached(e.target.checked)} /> SLA breached</label>
      </div>
      <Card>
        <DataTable rows={list.rows} onRow={(r) => setOpen(String(r.id))} empty="No requests match."
          columns={[{ key: "number", label: "Number" }, { key: "unit_number", label: "Unit" }, { key: "title", label: "Title" },
            { key: "category_name", label: "Category" }, { key: "priority", label: "Priority" }, { key: "status", label: "Status" },
            { key: "resolution_due_at", label: "Due", render: (r) => <span className={r.resolution_breached ? "text-red-600" : ""}>{dateTime(String(r.resolution_due_at ?? ""))}</span> }]} />
      </Card>
      {open && <Detail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
