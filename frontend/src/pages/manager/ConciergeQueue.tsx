import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { humanize, money } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Field, Input, Modal, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

function Work({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useGet<Row & { quotes: Row[] }>("concierge-detail", `/concierge/requests/${id}`);
  const act = useAct();
  const [quote, setQuote] = useState({ amount: "", scope_description: "" });
  const [ref, setRef] = useState("");
  const r = q.data;
  const type = r?.request_type as Row | undefined;
  const s = String(r?.status ?? "");
  return (
    <Modal open onClose={onClose} title={r ? `${String(r.number)} · ${String(type?.name)} · Unit ${String(r.unit_number)}` : "Request"}>
      {r && <>
        <div className="flex gap-2"><StatusBadge status={s} />{r.overdue ? <Badge tone="red">Overdue</Badge> : null}</div>
        <dl className="grid grid-cols-2 gap-1 text-sm">{Object.entries(r.details as Record<string, unknown>).map(([k, v]) => (
          <div key={k} className="contents"><dt className="text-slate-500">{humanize(k)}</dt><dd>{String(v)}</dd></div>))}</dl>
        {r.notes ? <p className="text-sm">Note: {String(r.notes)}</p> : null}
        <div className="flex flex-wrap gap-2">
          {s === "submitted" && <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/concierge/requests/${id}/acknowledge`, {}), "Acknowledged")}>Acknowledge</Button>}
          {(["quote", "pass_through"].includes(String(type?.pricing_model)) ? s === "accepted" : ["submitted", "acknowledged"].includes(s)) && <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/concierge/requests/${id}/start`, {}), "Started")}>Start</Button>}
          {["submitted", "acknowledged"].includes(s) && <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/concierge/requests/${id}/decline`, { note: "Not available" }), "Declined")}>Decline</Button>}
        </div>
        {["submitted", "acknowledged", "quoted"].includes(s) && ["quote", "pass_through"].includes(String(type?.pricing_model)) && (
          <Card title="Send a quote">
            <div className="space-y-2">
              <Field label="Amount (before service fee and tax)"><Input type="number" min={0} step="0.01" value={quote.amount} onChange={(e) => setQuote({ ...quote, amount: e.target.value })} /></Field>
              <Field label="What's included"><Textarea value={quote.scope_description} onChange={(e) => setQuote({ ...quote, scope_description: e.target.value })} /></Field>
              <Button size="sm" disabled={!quote.amount || !quote.scope_description} onClick={() => act.run(() => post(`/concierge/requests/${id}/quotes`, quote), "Quote sent to resident")}>Send quote</Button>
            </div>
          </Card>
        )}
        {r.quotes.map((qt) => <p key={String(qt.id)} className="text-sm">Quote v{String(qt.version)}: {money(String(qt.total))} · <StatusBadge status={String(qt.status)} /></p>)}
        {s === "in_progress" && (
          <div className="flex gap-2">
            <Input placeholder="Booking / reference number" value={ref} onChange={(e) => setRef(e.target.value)} />
            <Button size="sm" onClick={() => act.run(() => post(`/concierge/requests/${id}/fulfil`, { fulfilment_reference: ref || null }), "Marked fulfilled")}>Fulfilled</Button>
          </div>
        )}
        <Feedback error={act.error} notice={act.notice} />
      </>}
    </Modal>
  );
}

export default function ConciergeQueue() {
  const { projectId } = useAuth();
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const q = useList("concierge", "/concierge/requests", { project_id: projectId, status: status || undefined, page_size: 100 });
  return (
    <div>
      <PageHeader title="Concierge queue" subtitle="Resident requests to acknowledge, quote and fulfil within SLA." />
      <Select className="mb-3 w-48" value={status} placeholder="All open and closed" onChange={(e) => setStatus(e.target.value)}
        options={["submitted", "acknowledged", "quoted", "accepted", "in_progress", "fulfilled", "closed", "declined", "cancelled"].map((v) => ({ value: v, label: humanize(v) }))} />
      <Card>
        <DataTable rows={q.rows} onRow={(r) => setOpen(String(r.id))} empty="Queue is empty."
          columns={[{ key: "number", label: "Number" }, { key: "unit_number", label: "Unit" }, { key: "type", label: "Service", render: (r) => String((r.request_type as Row).name) },
            { key: "status", label: "Status" }, { key: "due_at", label: "Due", render: (r) => <span className={r.overdue ? "text-red-600" : ""}>{new Date(String(r.due_at)).toLocaleString()}</span> }]} />
      </Card>
      {open && <Work id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
