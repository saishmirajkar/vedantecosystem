import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { dateTime, humanize, money } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

interface FieldDef { key: string; label: string; type?: string; required?: boolean; options?: string[] }
interface RequestType { id: string; name: string; description: string | null; pricing_model: string; fields_schema: FieldDef[];
  price_estimate: string | null; service_fee: string; sla_minutes: number }

function NewRequest({ type, unitId, onClose, onDone }: { type: RequestType; unitId: string; onClose: () => void;
  onDone: (msg: string) => void }) {
  const [details, setDetails] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState("");
  const act = useAct();
  const missing = type.fields_schema.some((f) => f.required && !details[f.key]);
  const fee = type.pricing_model === "fixed" ? type.price_estimate : null;
  return (
    <Modal open onClose={onClose} title={type.name}
      footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button disabled={missing} loading={act.pending} onClick={() => act.run(async () => {
          await post("/concierge/requests", { unit_id: unitId, request_type_id: type.id, details, notes: notes || null, expected_fee: fee }, true);
          onDone("Request sent to the concierge desk");
        })}>{fee ? `Request · ${money(fee)}` : "Send request"}</Button></>}>
      {type.description && <p className="text-sm text-slate-600">{type.description}</p>}
      {type.fields_schema.map((f) => (
        <Field key={f.key} label={`${f.label}${f.required ? "" : " (optional)"}`}>
          {f.type === "select" ? <Select value={details[f.key] ?? ""} placeholder="Choose" onChange={(e) => setDetails({ ...details, [f.key]: e.target.value })}
            options={(f.options ?? []).map((o) => ({ value: o, label: humanize(o) }))} /> :
            <Input type={f.type === "date" ? "date" : f.type === "number" ? "number" : f.type === "time" ? "time" : "text"} value={details[f.key] ?? ""}
              onChange={(e) => setDetails({ ...details, [f.key]: e.target.value })} />}
        </Field>
      ))}
      <Field label="Notes (optional)"><Textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      <p className="text-xs text-slate-500">{type.pricing_model === "quote" || type.pricing_model === "pass_through"
        ? "The desk will send a quote. Nothing is charged until you accept it." : type.pricing_model === "free" ? "No charge." : "This fee is added to your dues once fulfilled."}</p>
      <Feedback error={act.error} notice={null} />
    </Modal>
  );
}

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useGet<Row & { quotes: Row[]; events: Row[] }>("concierge-detail", `/concierge/requests/${id}`);
  const act = useAct();
  const r = q.data;
  return (
    <Modal open onClose={onClose} title={r ? `${String(r.number)} · ${String((r.request_type as Row).name)}` : "Request"}>
      {r && <>
        <StatusBadge status={String(r.status)} />
        <dl className="grid grid-cols-2 gap-1 text-sm">{Object.entries(r.details as Record<string, unknown>).map(([k, v]) => (
          <div key={k} className="contents"><dt className="text-slate-500">{humanize(k)}</dt><dd>{String(v)}</dd></div>))}</dl>
        {r.quotes.map((qt) => (
          <Card key={String(qt.id)} title={`Quote v${String(qt.version)}`} actions={<StatusBadge status={String(qt.status)} />}>
            <p className="text-sm">{String(qt.scope_description)}</p>
            <p className="mt-1 text-sm">Amount {money(String(qt.amount))} + fee {money(String(qt.service_fee))} + tax {money(String(qt.tax_amount))} = <strong>{money(String(qt.total))}</strong></p>
            {qt.valid_until ? <p className="text-xs text-slate-500">Valid until {dateTime(String(qt.valid_until))}</p> : null}
            {qt.status === "pending" && <div className="mt-2 flex gap-2">
              <Button size="sm" onClick={() => act.run(() => post(`/concierge/quotes/${String(qt.id)}/accept`, { params_hash: qt.params_hash, expected_total: qt.total }), "Quote accepted")}>Accept {money(String(qt.total))}</Button>
              <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/concierge/quotes/${String(qt.id)}/decline`, {}), "Quote declined")}>Decline</Button>
            </div>}
          </Card>
        ))}
        {["submitted", "acknowledged", "quoted"].includes(String(r.status)) &&
          <Button variant="ghost" size="sm" onClick={() => act.run(() => post(`/concierge/requests/${id}/cancel`, {}), "Request cancelled")}>Cancel request</Button>}
        {r.status === "fulfilled" && !r.rating && <div className="flex gap-1">{[5, 4, 3, 2, 1].map((n) => (
          <Button key={n} size="sm" variant="secondary" onClick={() => act.run(() => post(`/concierge/requests/${id}/confirm`, { rating: n }), "Thanks!")}>{n} ★</Button>))}</div>}
        <Feedback error={act.error} notice={act.notice} />
      </>}
    </Modal>
  );
}

export default function ResidentConcierge() {
  const { me, unitId } = useAuth();
  const unit = me?.units.find((u) => u.unit_id === unitId);
  const types = useList<RequestType>("concierge-types", "/concierge/services", { project_id: unit?.project_id }, { enabled: !!unit });
  const reqs = useList("concierge", "/concierge/requests", { unit_id: unitId, page_size: 50 }, { enabled: !!unitId });
  const [type, setType] = useState<RequestType | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  if (!unit) return <Empty>No unit linked.</Empty>;
  return (
    <div className="space-y-4">
      <PageHeader title="Lifestyle concierge" subtitle="Travel, tickets, reservations, couriers, gifting and more, handled by the desk." />
      <Feedback error={null} notice={flash} />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {(types.rows ?? []).map((t) => (
          <button key={t.id} onClick={() => setType(t)} className="rounded-[24px] bg-card p-5 text-left ring-1 ring-transparent transition hover:bg-white hover:ring-black/10 focus-visible:outline-2 focus-visible:outline-ink">
            <p className="font-medium">{t.name}</p>
            <p className="text-xs text-slate-500">{t.pricing_model === "fixed" && t.price_estimate ? money(t.price_estimate) : humanize(t.pricing_model)}
              {" · "}within {Math.round(t.sla_minutes / 60)}h</p>
          </button>
        ))}
      </div>
      <Card title="Your requests">
        <DataTable rows={reqs.rows} onRow={(r) => setOpen(String(r.id))} empty="No requests yet."
          columns={[{ key: "number", label: "Number" }, { key: "type", label: "Service", render: (r) => String((r.request_type as Row).name) },
            { key: "status", label: "Status" }, { key: "due_at", label: "Due" }, { key: "created_at", label: "Raised" }]} />
      </Card>
      {type && <NewRequest type={type} unitId={unit.unit_id} onClose={() => setType(null)} onDone={(m) => { setType(null); setFlash(m); }} />}
      {open && <Detail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
