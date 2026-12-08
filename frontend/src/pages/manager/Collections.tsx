import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList } from "@/lib/data";
import { humanize, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Field, Input, PageHeader, Select, Stat } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { Bars } from "@/components/Charts";

interface Summary { billed: number; collected: number; collection_rate: number | null; outstanding: number; overdue: number;
  aging: Record<string, number>; units_overdue: number }

export default function Collections() {
  const { projectId, can } = useAuth();
  const [range, setRange] = useState({ start: todayISO(-90), end: todayISO() });
  const s = useGet<Summary>("collections", "/billing/collections", { ...range, project_id: projectId });
  const overdue = useList("invoices", "/billing/invoices", { project_id: projectId, overdue: true, page_size: 50 });
  const [pay, setPay] = useState({ unit_number: "", unit_id: "", amount: "", method: "bank_transfer", reference: "" });
  const units = useList<{ id: string; unit_number: string }>("units", "/units", { project_id: projectId, q: pay.unit_number, page_size: 10 },
    { enabled: pay.unit_number.length >= 2 && !pay.unit_id });
  const act = useAct();
  const d = s.data;
  return (
    <div className="space-y-4">
      <PageHeader title="Collections" subtitle="Billed versus collected, ageing of dues and offline payments."
        actions={<div className="flex gap-2"><Input type="date" aria-label="From" value={range.start} onChange={(e) => setRange({ ...range, start: e.target.value })} />
          <Input type="date" aria-label="To" value={range.end} onChange={(e) => setRange({ ...range, end: e.target.value })} /></div>} />
      {d && <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="Billed" value={money(d.billed)} />
        <Stat label="Collected" value={money(d.collected)} tone="green" />
        <Stat label="Collection rate" value={d.collection_rate == null ? "—" : `${d.collection_rate}%`} />
        <Stat label="Outstanding" value={money(d.outstanding)} />
        <Stat label="Overdue" value={money(d.overdue)} tone={d.overdue > 0 ? "red" : undefined} hint={`${d.units_overdue} units`} />
      </div>}
      <div className="grid gap-4 lg:grid-cols-2">
        {d && <Card title="Ageing of outstanding dues">
          <Bars data={Object.entries(d.aging).map(([k, v]) => ({ bucket: humanize(k).replace("1 30", "1–30").replace("31 60", "31–60").replace("61 90", "61–90").replace("90 plus", "90+"), amount: v }))} x="bucket" y="amount" />
        </Card>}
        {can("record_offline_payment") && <Card title="Record an offline payment">
          <div className="space-y-3">
            <Field label="Unit">
              <Input value={pay.unit_number} placeholder="Type a unit number" onChange={(e) => setPay({ ...pay, unit_number: e.target.value, unit_id: "" })} />
            </Field>
            {!pay.unit_id && (units.rows ?? []).length > 0 && <div className="flex flex-wrap gap-1">{(units.rows ?? []).map((u) => (
              <Button key={u.id} size="sm" variant="secondary" onClick={() => setPay({ ...pay, unit_id: u.id, unit_number: u.unit_number })}>{u.unit_number}</Button>))}</div>}
            <div className="grid grid-cols-2 gap-2">
              <Field label="Amount"><Input type="number" min={1} step="0.01" value={pay.amount} onChange={(e) => setPay({ ...pay, amount: e.target.value })} /></Field>
              <Field label="Method"><Select value={pay.method} onChange={(e) => setPay({ ...pay, method: e.target.value })}
                options={["bank_transfer", "cheque", "cash", "upi"].map((m) => ({ value: m, label: humanize(m) }))} /></Field>
            </div>
            <Field label="Reference" hint="Cheque or transaction reference. Never enter full bank account numbers.">
              <Input value={pay.reference} maxLength={64} onChange={(e) => setPay({ ...pay, reference: e.target.value })} /></Field>
            <Button disabled={!pay.unit_id || !pay.amount} loading={act.pending} onClick={() => act.run(async () => {
              await post("/billing/payments/offline", { unit_id: pay.unit_id, amount: pay.amount, method: pay.method, reference: pay.reference || null }, true);
              setPay({ unit_number: "", unit_id: "", amount: "", method: "bank_transfer", reference: "" });
            }, "Payment recorded and allocated to the oldest dues")}>Record payment</Button>
            <Feedback error={act.error} notice={act.notice} />
          </div>
        </Card>}
      </div>
      <Card title="Overdue invoices">
        <DataTable rows={overdue.rows} empty="No overdue invoices." columns={[{ key: "number", label: "Invoice" }, { key: "unit_number", label: "Unit" },
          { key: "due_date", label: "Due" }, { key: "total", label: "Total" }, { key: "outstanding", label: "Outstanding" }, { key: "status", label: "Status" }]} />
      </Card>
    </div>
  );
}
