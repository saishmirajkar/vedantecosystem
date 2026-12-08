import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { date, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Stat, Tabs } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

interface Dues { outstanding: number; overdue: number; advance_credit: number; next_due_date: string | null; can_pay: boolean;
  open_invoices: Row[] }

export default function ResidentBilling() {
  const { unitId, meta } = useAuth();
  const [tab, setTab] = useState<"invoices" | "payments" | "ledger">("invoices");
  const dues = useGet<Dues>("dues", "/billing/dues", { unit_id: unitId }, { enabled: !!unitId });
  const invoices = useList("invoices", "/billing/invoices", { unit_id: unitId, page_size: 50 }, { enabled: !!unitId });
  const payments = useList("payments", "/billing/payments", { unit_id: unitId, page_size: 50 }, { enabled: !!unitId });
  const ledger = useList("ledger", "/billing/ledger", { unit_id: unitId, page_size: 100 }, { enabled: !!unitId && tab === "ledger" });
  const [invoice, setInvoice] = useState<Row | null>(null);
  const [amount, setAmount] = useState("");
  const act = useAct();
  const pay = () => act.run(async () => {
    const r = await post<{ checkout_url: string }>("/billing/payments/link", { unit_id: unitId, amount: amount || null }, true);
    window.location.assign(r.checkout_url);
  });
  if (!unitId) return <Empty>No unit linked.</Empty>;
  const d = dues.data;
  return (
    <div className="space-y-4">
      <PageHeader title="Dues & payments" subtitle="Maintenance, amenity, service and concierge charges for your unit."
        actions={meta?.payment_sandbox ? <Badge tone="violet">Sandbox: no real money moves</Badge> : undefined} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Outstanding" value={d ? money(d.outstanding) : "…"} />
        <Stat label="Overdue" value={d ? money(d.overdue) : "…"} tone={d && d.overdue > 0 ? "red" : undefined} />
        <Stat label="Advance credit" value={d ? money(d.advance_credit) : "…"} tone={d && d.advance_credit > 0 ? "green" : undefined} />
        <Stat label={d?.next_due_date && d.next_due_date < todayISO() ? "Oldest unpaid due" : "Next due"} value={d?.next_due_date ? date(d.next_due_date) : "—"}
          tone={d?.next_due_date && d.next_due_date < todayISO() ? "red" : undefined} />
      </div>
      {d && d.can_pay && d.outstanding > 0 && (
        <Card title="Pay online">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Amount" hint="Leave blank to pay the full outstanding amount.">
              <Input type="number" min={1} step="0.01" placeholder={String(d.outstanding)} value={amount} onChange={(e) => setAmount(e.target.value)} className="w-44" /></Field>
            <Button loading={act.pending} onClick={pay}>Pay {money(amount || d.outstanding)}</Button>
          </div>
          <p className="mt-2 text-xs text-slate-500">You'll be taken to the payment page. Card or bank details are never stored by this platform.</p>
          <Feedback error={act.error} notice={null} />
        </Card>
      )}
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "invoices", label: "Invoices" }, { value: "payments", label: "Payments" }, { value: "ledger", label: "Ledger" }]} />
      <Card>
        {tab === "invoices" && <DataTable rows={invoices.rows} onRow={setInvoice} empty="No invoices yet."
          columns={[{ key: "number", label: "Invoice" }, { key: "issue_date", label: "Issued" }, { key: "due_date", label: "Due" },
            { key: "total", label: "Total" }, { key: "outstanding", label: "Outstanding" }, { key: "status", label: "Status" }]} />}
        {tab === "payments" && <DataTable rows={payments.rows} empty="No payments yet."
          columns={[{ key: "number", label: "Payment" }, { key: "method", label: "Method" }, { key: "amount", label: "Amount" },
            { key: "paid_at", label: "Paid" }, { key: "status", label: "Status" }]} />}
        {tab === "ledger" && <DataTable rows={ledger.rows} empty="No ledger entries."
          columns={[{ key: "created_at", label: "Date" }, { key: "entry_type", label: "Type" }, { key: "description", label: "Description" },
            { key: "debit", label: "Debit" }, { key: "credit", label: "Credit" }, { key: "balance_after", label: "Balance" }]} />}
      </Card>
      {invoice && (
        <Modal open onClose={() => setInvoice(null)} title={String(invoice.number)}>
          <DataTable rows={invoice.lines as Row[]} columns={[{ key: "description", label: "Item" }, { key: "amount", label: "Amount" },
            { key: "tax_amount", label: "Tax" }, { key: "total", label: "Total" }]} />
          <p className="text-right text-sm">Paid {money(String(invoice.amount_paid))} · Outstanding <strong>{money(String(invoice.outstanding))}</strong></p>
        </Modal>
      )}
    </div>
  );
}
