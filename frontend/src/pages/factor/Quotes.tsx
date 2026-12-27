import { useState } from "react";
import { patch, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { date, humanize, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, StatusBadge, Tabs, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { useDevelopmentId } from "./common";

interface Quote { id: string; vendor_id: string; vendor: string | null; amount: string; vat: string; timescale_days: number | null; notes: string | null; status: string }
interface QR extends Row { id: string; number: string; title: string; scope: string; category: string; status: string; due_date: string;
  quotes_needed: number; quotes_received: number; estimated_cost: string | null; invited: string[] | null; quotes: Quote[]; quoted: boolean }

function QuoteRequestCard({ qr, staff }: { qr: QR; staff: boolean }) {
  const act = useAct();
  const [q, setQ] = useState({ amount: "", vat: "", timescale_days: "", notes: "" });
  return (
    <Card title={`${qr.number} · ${qr.title}`} actions={<StatusBadge status={qr.status} />}>
      <p className="text-sm text-slate-700">{qr.scope}</p>
      <p className="mt-1 text-xs text-slate-500">{humanize(qr.category)} · quotes by {date(qr.due_date)} · {qr.quotes_received} of {qr.quotes_needed} received
        {staff && qr.estimated_cost ? ` · estimate ${money(qr.estimated_cost)}` : ""}{staff && qr.invited ? ` · invited: ${qr.invited.join(", ")}` : ""}</p>
      {qr.status === "consulting" && staff && <p className="mt-2 rounded-xl bg-violet-50 px-3 py-2 text-sm text-violet-800">Above the consultation threshold:
        consult the homeowners, then approve the AI's recommendation under AI decisions or award a quote here.</p>}
      {qr.quotes.length > 0 && <div className="mt-3"><DataTable rows={qr.quotes as unknown as Row[]} columns={[
        { key: "vendor", label: "Contractor" }, { key: "amount", label: "Price (excl. VAT)", render: (r) => money(String(r.amount)) },
        { key: "vat", label: "VAT", render: (r) => money(String(r.vat)) }, { key: "timescale_days", label: "Days" }, { key: "status", label: "Status" },
        ...(staff && ["open", "consulting"].includes(qr.status) ? [{ key: "award", label: "", render: (r: Row) => <Button size="sm" variant="secondary"
          loading={act.pending} onClick={() => act.run(() => post(`/quote-requests/${qr.id}/award`, { quote_id: r.id, note: "Awarded by the property manager" }),
            "Awarded and instructed")}>Award</Button> }] : [])]} /></div>}
      {!staff && qr.status === "open" && !qr.quoted && <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Field label="Price excl. VAT"><Input type="number" min={1} step="0.01" value={q.amount} onChange={(e) => setQ({ ...q, amount: e.target.value })} /></Field>
        <Field label="VAT"><Input type="number" min={0} step="0.01" value={q.vat} onChange={(e) => setQ({ ...q, vat: e.target.value })} /></Field>
        <Field label="Days to complete"><Input type="number" min={1} value={q.timescale_days} onChange={(e) => setQ({ ...q, timescale_days: e.target.value })} /></Field>
        <div className="flex items-end"><Button disabled={!q.amount} loading={act.pending} onClick={() => act.run(() => post(`/quote-requests/${qr.id}/quotes`, {
          amount: q.amount, vat: q.vat || "0", timescale_days: q.timescale_days ? Number(q.timescale_days) : null, notes: q.notes || null }), "Quote submitted")}>Submit quote</Button></div>
        <div className="col-span-2 sm:col-span-4"><Field label="Notes"><Input value={q.notes} onChange={(e) => setQ({ ...q, notes: e.target.value })} /></Field></div>
      </div>}
      <Feedback error={act.error} notice={act.notice} />
    </Card>
  );
}

function NewQuoteRequest({ pid, contractors, onClose }: { pid: string; contractors: Row[]; onClose: () => void }) {
  const act = useAct();
  const [f, setF] = useState({ title: "", scope: "", category: "roofing", quotes_needed: "2", due_date: todayISO(10), estimated_cost: "" });
  const [picked, setPicked] = useState<string[]>([]);
  const eligible = contractors.filter((c) => c.is_approved && c.insurance_ok);
  return (
    <Modal open onClose={onClose} title="Ask for quotations" footer={<Button disabled={!picked.length} loading={act.pending} onClick={() => act.run(async () => {
      await post("/quote-requests", { project_id: pid, ...f, quotes_needed: Number(f.quotes_needed), vendor_ids: picked, estimated_cost: f.estimated_cost || null });
      onClose();
    }, "Contractors invited")}>Send to contractors</Button>}>
      <Field label="Title"><Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="Scope of works"><Textarea rows={3} value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })} /></Field>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Trade"><Input value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} /></Field>
        <Field label="Quotes needed"><Input type="number" min={1} max={5} value={f.quotes_needed} onChange={(e) => setF({ ...f, quotes_needed: e.target.value })} /></Field>
        <Field label="Quotes by"><Input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} /></Field>
        <Field label="Your estimate"><Input type="number" min={0} value={f.estimated_cost} onChange={(e) => setF({ ...f, estimated_cost: e.target.value })} /></Field>
      </div>
      <Field label="Invite" hint="Only approved contractors with in-date insurance.">
        <div className="flex flex-wrap gap-1.5">{eligible.map((c) => { const id = String(c.id); const on = picked.includes(id); return (
          <Button key={id} size="sm" variant={on ? "primary" : "secondary"} onClick={() => setPicked(on ? picked.filter((x) => x !== id) : [...picked, id])}>{String(c.name)}</Button>); })}</div>
      </Field>
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

function Contractors({ rows }: { rows: Row[] | undefined }) {
  const { can } = useAuth();
  const act = useAct();
  return (
    <Card title="Contractors">
      <Feedback error={act.error} notice={act.notice} />
      <DataTable rows={rows} empty="No contractors yet." columns={[
        { key: "name", label: "Contractor" }, { key: "services", label: "Trades", render: (r) => ((r.services as string[]) ?? []).map(humanize).join(", ") },
        { key: "is_approved", label: "Approved", render: (r) => <Badge tone={r.is_approved ? "green" : "slate"}>{r.is_approved ? "Approved" : "Not approved"}</Badge> },
        { key: "insurance_expiry", label: "Insurance", render: (r) => <span className={r.insurance_ok ? "" : "text-red-700"}>{r.insurance_expiry ? date(String(r.insurance_expiry)) : "Not recorded"}</span> },
        { key: "reviews", label: "Reviews" },
        { key: "to_standard", label: "To standard", render: (r) => r.to_standard == null ? "—" : `${Math.round(Number(r.to_standard) * 100)}%` },
        { key: "score", label: "Score", render: (r) => Number(r.score).toFixed(2) }, { key: "open_jobs", label: "Open jobs" },
        ...(can("manage_vendors") ? [{ key: "toggle", label: "", render: (r: Row) => <Button size="sm" variant="ghost" onClick={() =>
          act.run(() => patch(`/vendors/${String(r.id)}`, { is_approved: !r.is_approved }), r.is_approved ? "Removed from the approved list" : "Approved")}>
          {r.is_approved ? "Remove" : "Approve"}</Button> }] : [])]} />
    </Card>
  );
}

export default function Quotes() {
  const { can } = useAuth();
  const pid = useDevelopmentId();
  const staff = can("manage_quotes");
  const [tab, setTab] = useState<"open" | "consulting" | "awarded" | "contractors">("open");
  const [creating, setCreating] = useState(false);
  const qrs = useList<QR>("quote-requests", "/quote-requests", { project_id: staff ? pid : null, status: tab === "contractors" ? null : tab });
  const contractors = useList("contractors", "/contractors", { project_id: pid }, { enabled: staff && !!pid });
  return (
    <div className="space-y-4">
      <PageHeader title={staff ? "Quotes & contractors" : "Quotations"} subtitle={staff
        ? "The Contractors agent invites quotes above the statement's threshold and recommends the best value."
        : "Repairs you have been invited to quote for."}
        actions={staff && pid ? <Button size="sm" onClick={() => setCreating(true)}>Ask for quotes</Button> : undefined} />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "open", label: "Open" }, { value: "consulting", label: "Consulting owners" },
        { value: "awarded", label: "Awarded" }, ...(staff ? [{ value: "contractors" as const, label: "Contractors" }] : [])]} />
      {tab === "contractors" ? <Contractors rows={contractors.rows} /> :
        (qrs.rows?.length ? qrs.rows.map((qr) => <QuoteRequestCard key={qr.id} qr={qr} staff={staff} />) : <Empty>Nothing here.</Empty>)}
      {creating && pid && <NewQuoteRequest pid={pid} contractors={contractors.rows ?? []} onClose={() => setCreating(false)} />}
    </div>
  );
}

export function ContractorInvoices() {
  const act = useAct();
  const invoices = useList("contractor-invoices", "/contractor-invoices");
  const done = useList("done-jobs", "/work-orders", { status: "closed", page_size: 50 });
  const completed = useList("completed-jobs", "/work-orders", { status: "completed", page_size: 50 });
  const jobs = [...(completed.rows ?? []), ...(done.rows ?? [])];
  const [f, setF] = useState({ work_order_id: "", supplier_reference: "", amount: "", vat: "", description: "" });
  return (
    <div className="space-y-4">
      <PageHeader title="Invoices" subtitle="Invoice completed jobs. The Finance agent checks them against the instructed price." />
      <Card title="Send an invoice">
        {jobs.length === 0 ? <Empty>No completed jobs to invoice.</Empty> : <div className="grid gap-2 sm:grid-cols-2">
          <Field label="Job"><Select value={f.work_order_id} placeholder="Choose a job" onChange={(e) => setF({ ...f, work_order_id: e.target.value })}
            options={jobs.map((j) => ({ value: String(j.id), label: `${String(j.number)} · ${String(j.title)}` }))} /></Field>
          <Field label="Your invoice number"><Input value={f.supplier_reference} onChange={(e) => setF({ ...f, supplier_reference: e.target.value })} /></Field>
          <Field label="Amount excl. VAT"><Input type="number" min={0} step="0.01" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
          <Field label="VAT"><Input type="number" min={0} step="0.01" value={f.vat} onChange={(e) => setF({ ...f, vat: e.target.value })} /></Field>
          <div className="sm:col-span-2"><Field label="Description"><Input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field></div>
          <div><Button disabled={!f.work_order_id || !f.supplier_reference || !f.amount} loading={act.pending} onClick={() => act.run(async () => {
            await post("/contractor-invoices", { ...f, vat: f.vat || "0", description: f.description || null });
            setF({ work_order_id: "", supplier_reference: "", amount: "", vat: "", description: "" });
          }, "Invoice sent")}>Send invoice</Button></div>
        </div>}
        <Feedback error={act.error} notice={act.notice} />
      </Card>
      <Card title="Your invoices">
        <DataTable rows={invoices.rows} empty="No invoices yet." columns={[{ key: "supplier_reference", label: "Invoice" }, { key: "work_order", label: "Job" },
          { key: "total", label: "Total", render: (r) => money(String(r.total)) }, { key: "received_on", label: "Received" },
          { key: "held_reason", label: "Note" }, { key: "status", label: "Status" }]} />
      </Card>
    </div>
  );
}
