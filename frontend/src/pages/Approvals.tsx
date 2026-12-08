import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { cell, humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Input, Modal, PageHeader, Select, StatusBadge } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

export default function Approvals() {
  const { projectId } = useAuth();
  const [status, setStatus] = useState("pending");
  const [open, setOpen] = useState<Row | null>(null);
  const [note, setNote] = useState("");
  const q = useList("approvals", "/approvals", { status, project_id: projectId, page_size: 100 });
  const act = useAct();
  const decide = (kind: "approve" | "reject") => open && act.run(async () => {
    await post(`/approvals/${String(open.id)}/${kind}`, { note: note || null, params_hash: open.params_hash });
    setOpen(null); setNote("");
  }, kind === "approve" ? "Approved and executed" : "Rejected");
  return (
    <div>
      <PageHeader title="Approvals" subtitle="Cost-bearing and sensitive actions wait here. You cannot approve your own request." />
      <Select className="mb-3 w-44" value={status} onChange={(e) => setStatus(e.target.value)}
        options={["pending", "approved", "rejected", "expired", "all"].map((s) => ({ value: s, label: humanize(s) }))} />
      <Feedback error={act.error} notice={act.notice} />
      <Card>
        <DataTable rows={q.rows} onRow={setOpen} empty="Nothing here."
          columns={[{ key: "title", label: "Action" }, { key: "action_type", label: "Type" }, { key: "amount", label: "Amount" },
            { key: "requested_by_name", label: "Requested by" }, { key: "created_at", label: "Requested" }, { key: "status", label: "Status" }]} />
      </Card>
      {open && (
        <Modal open onClose={() => setOpen(null)} title={String(open.title)}
          footer={open.can_decide ? <><Button variant="danger" loading={act.pending} onClick={() => decide("reject")}>Reject</Button>
            <Button loading={act.pending} onClick={() => decide("approve")}>Approve</Button></> : undefined}>
          <StatusBadge status={String(open.status)} />
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
            {Object.entries(open.params as Record<string, unknown>).map(([k, v]) => (
              <div key={k} className="contents"><dt className="text-slate-500">{humanize(k)}</dt><dd>{cell(k, v)}</dd></div>))}
          </dl>
          {open.can_decide ? <Input placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} /> :
            open.status === "pending" ? <p className="text-sm text-slate-500">Waiting for someone with the required authority.</p> : null}
          {open.decision_note ? <p className="text-sm">Decision note: {String(open.decision_note)}</p> : null}
        </Modal>
      )}
    </div>
  );
}
