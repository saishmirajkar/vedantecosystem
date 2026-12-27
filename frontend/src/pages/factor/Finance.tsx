import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { humanize, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, Tabs } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { useDevelopmentId } from "./common";

interface Dev { funds: { id: string; name: string; kind: string; balance: string; target_balance: string | null }[];
  budgets: { id: string; label: string; status: string; total_budget: string; total_spent: string; period_start: string; period_end: string }[];
  cost_groups: { id: string; name: string }[] }

function Invoices() {
  const { can } = useAuth();
  const pid = useDevelopmentId();
  const [status, setStatus] = useState("received");
  const rows = useList("contractor-invoices", "/contractor-invoices", { project_id: pid, status: status || null });
  const act = useAct();
  const [paying, setPaying] = useState<Row | null>(null);
  const [ref, setRef] = useState("");
  return (
    <Card title="Contractor invoices" actions={<Select className="w-40" value={status} onChange={(e) => setStatus(e.target.value)} placeholder="All"
      options={["received", "held", "approved", "paid", "rejected"].map((v) => ({ value: v, label: humanize(v) }))} />}>
      <p className="mb-2 text-sm text-slate-600">The Finance agent approves invoices within the tolerance of the instructed price once the work is accepted,
        and shares the cost between owners by their title-deed shares. Anything else is held for you.</p>
      <Feedback error={act.error} notice={act.notice} />
      <DataTable rows={rows.rows} empty="No invoices." columns={[
        { key: "vendor", label: "Contractor" }, { key: "supplier_reference", label: "Invoice" }, { key: "work_order", label: "Job" },
        { key: "total", label: "Total", render: (r) => money(String(r.total)) }, { key: "cost_group", label: "Shared by" },
        { key: "held_reason", label: "Note" }, { key: "status", label: "Status" },
        { key: "act", label: "", render: (r) => <div className="flex gap-1">
          {["received", "held"].includes(String(r.status)) && can("approve_contractor_invoice") && <Button size="sm" variant="secondary"
            onClick={() => act.run(() => post(`/contractor-invoices/${String(r.id)}/approve`), "Approved and recharged to owners")}>Approve</Button>}
          {r.status === "approved" && can("pay_contractors") && <Button size="sm" onClick={() => setPaying(r)}>Record payment</Button>}</div> }]} />
      <Modal open={!!paying} onClose={() => setPaying(null)} title="Record payment" footer={<Button disabled={ref.length < 2} loading={act.pending}
        onClick={() => paying && act.run(async () => { await post(`/contractor-invoices/${String(paying.id)}/pay`, { reference: ref }); setPaying(null); setRef(""); },
          "Payment recorded against the fund")}>Save</Button>}>
        <p className="text-sm">{String(paying?.vendor ?? "")} · {money(String(paying?.total ?? ""))}</p>
        <Field label="Payment reference" hint="e.g. BACS reference. Never enter bank account numbers."><Input value={ref} onChange={(e) => setRef(e.target.value)} /></Field>
      </Modal>
    </Card>
  );
}

function Funds({ dev, pid }: { dev: Dev; pid: string }) {
  const { can } = useAuth();
  const act = useAct();
  const [fund, setFund] = useState<string | null>(null);
  const [m, setM] = useState({ kind: "contribution", direction: "in", amount: "", description: "" });
  const [newFund, setNewFund] = useState({ name: "", kind: "sinking", target_balance: "" });
  const moves = useList("fund-moves", `/funds/${fund}/movements`, undefined, { enabled: !!fund });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Funds">
        <DataTable rows={dev.funds} onRow={(f) => setFund(f.id)} empty="No funds." columns={[{ key: "name", label: "Fund" }, { key: "kind", label: "Type" },
          { key: "balance", label: "Balance", render: (f) => money(f.balance) }, { key: "target_balance", label: "Target", render: (f) => money(f.target_balance) }]} />
        {can("manage_funds") && <div className="mt-3 grid grid-cols-3 gap-2">
          <Field label="New fund"><Input value={newFund.name} onChange={(e) => setNewFund({ ...newFund, name: e.target.value })} /></Field>
          <Field label="Type"><Select value={newFund.kind} onChange={(e) => setNewFund({ ...newFund, kind: e.target.value })}
            options={["float", "sinking", "reserve"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <div className="flex items-end"><Button size="sm" disabled={newFund.name.length < 2} onClick={() => act.run(async () => {
            await post("/funds", { project_id: pid, name: newFund.name, kind: newFund.kind, target_balance: newFund.target_balance || null });
            setNewFund({ name: "", kind: "sinking", target_balance: "" });
          }, "Fund created")}>Create</Button></div></div>}
        <Feedback error={act.error} notice={act.notice} />
      </Card>
      <Card title={fund ? `Movements · ${dev.funds.find((f) => f.id === fund)?.name ?? ""}` : "Movements"}>
        {!fund ? <Empty>Choose a fund.</Empty> : <>
          <DataTable rows={moves.rows} empty="No movements." columns={[{ key: "at", label: "When" }, { key: "kind", label: "Type" },
            { key: "amount", label: "Amount", render: (r) => `${r.direction === "out" ? "−" : "+"}${money(String(r.amount))}` },
            { key: "balance_after", label: "Balance", render: (r) => money(String(r.balance_after)) }, { key: "description", label: "What" }]} />
          {can("manage_funds") && <div className="mt-3 grid grid-cols-2 gap-2">
            <Field label="Type"><Select value={m.kind} onChange={(e) => setM({ ...m, kind: e.target.value, direction: e.target.value === "expenditure" ? "out" : m.direction })}
              options={["contribution", "expenditure", "interest", "adjustment"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
            <Field label="Direction"><Select value={m.direction} onChange={(e) => setM({ ...m, direction: e.target.value })}
              options={[{ value: "in", label: "Into the fund" }, { value: "out", label: "Out of the fund" }]} /></Field>
            <Field label="Amount"><Input type="number" min={0} step="0.01" value={m.amount} onChange={(e) => setM({ ...m, amount: e.target.value })} /></Field>
            <Field label="Description"><Input value={m.description} onChange={(e) => setM({ ...m, description: e.target.value })} /></Field>
            <div><Button size="sm" disabled={!m.amount || m.description.length < 3} onClick={() => act.run(async () => {
              await post(`/funds/${fund}/movements`, m); setM({ ...m, amount: "", description: "" });
            }, "Recorded")}>Record</Button></div></div>}
        </>}
      </Card>
    </div>
  );
}

function Budgets({ dev, pid }: { dev: Dev; pid: string }) {
  const { can } = useAuth();
  const act = useAct();
  const [f, setF] = useState({ label: `${new Date().getFullYear()}/${String(new Date().getFullYear() + 1).slice(2)}`, period_start: todayISO(),
    period_end: todayISO(364), explanation: "" });
  const [lines, setLines] = useState([{ category: "roofing", amount: "", explanation: "" }, { category: "cleaning", amount: "", explanation: "" },
    { category: "grounds", amount: "", explanation: "" }]);
  return (
    <div className="space-y-4">
      <Card title="Budgets">
        <Feedback error={act.error} notice={act.notice} />
        <DataTable rows={dev.budgets} empty="No budgets yet." columns={[{ key: "label", label: "Budget" },
          { key: "period_start", label: "From" }, { key: "period_end", label: "To" },
          { key: "total_budget", label: "Budget", render: (b) => money(b.total_budget) }, { key: "total_spent", label: "Spent", render: (b) => money(b.total_spent) },
          { key: "status", label: "Status" },
          { key: "next", label: "", render: (b) => can("manage_funds") && b.status !== "approved" ? <Button size="sm" variant="secondary" onClick={() =>
            act.run(() => post(`/budgets/${b.id}/status`, { status: b.status === "draft" ? "proposed" : "approved" }),
              b.status === "draft" ? "Proposed to homeowners" : "Approved")}>{b.status === "draft" ? "Propose to owners" : "Approve"}</Button> : null }]} />
      </Card>
      {can("manage_funds") && <Card title="New budget">
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="Label"><Input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></Field>
          <Field label="From"><Input type="date" value={f.period_start} onChange={(e) => setF({ ...f, period_start: e.target.value })} /></Field>
          <Field label="To"><Input type="date" value={f.period_end} onChange={(e) => setF({ ...f, period_end: e.target.value })} /></Field>
        </div>
        <Field label="Explanation for homeowners"><Input value={f.explanation} onChange={(e) => setF({ ...f, explanation: e.target.value })} /></Field>
        {lines.map((l, i) => <div key={i} className="grid grid-cols-3 gap-2">
          <Field label="Category"><Input value={l.category} onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, category: e.target.value } : x))} /></Field>
          <Field label="Amount"><Input type="number" min={0} value={l.amount} onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, amount: e.target.value } : x))} /></Field>
          <Field label="Why"><Input value={l.explanation} onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, explanation: e.target.value } : x))} /></Field>
        </div>)}
        <div className="mt-2 flex gap-2">
          <Button size="sm" variant="secondary" onClick={() => setLines([...lines, { category: "", amount: "", explanation: "" }])}>Add line</Button>
          <Button size="sm" onClick={() => act.run(() => post("/budgets", { project_id: pid, ...f, explanation: f.explanation || null,
            lines: lines.filter((l) => l.category && l.amount).map((l) => ({ ...l, explanation: l.explanation || null })) }), "Draft budget saved")}>Save draft</Button>
        </div>
      </Card>}
    </div>
  );
}

function Arrears({ pid }: { pid: string }) {
  const rows = useList("arrears", "/arrears", { project_id: pid });
  const act = useAct();
  return (
    <Card title="Outstanding contributions" actions={<Button size="sm" variant="secondary" onClick={() =>
      act.run(() => post(`/ai-decisions/run/arrears?project_id=${pid}`), "The Finance agent took the next step where one was due")}>Run debt recovery check</Button>}>
      <p className="mb-2 text-sm text-slate-600">Debt recovery follows the steps in the Written Statement, one at a time. Legal action always needs a person,
        and nothing is sent while the owner has an open complaint about charges.</p>
      <Feedback error={act.error} notice={act.notice} />
      <DataTable rows={rows.rows} empty="No arrears." columns={[{ key: "unit", label: "Flat" },
        { key: "owners", label: "Owners", render: (r) => ((r.owners as string[]) ?? []).join(", ") },
        { key: "amount", label: "Overdue", render: (r) => money(String(r.amount)) }, { key: "oldest_due_date", label: "Since" },
        { key: "days_overdue", label: "Days" },
        { key: "steps", label: "Steps taken", render: (r) => ((r.steps as string[]) ?? []).map((s) => <Badge key={s}>{humanize(s)}</Badge>) }]} />
    </Card>
  );
}

export default function Finance() {
  const pid = useDevelopmentId();
  const [tab, setTab] = useState<"invoices" | "funds" | "budgets" | "arrears">("invoices");
  const dev = useGet<Dev>("development", `/projects/${pid}/development`, undefined, { enabled: !!pid });
  if (!pid) return <Empty>No development selected.</Empty>;
  return (
    <div className="space-y-4">
      <PageHeader title="Finance" subtitle="Contractor invoices, maintenance funds, budgets and outstanding contributions." />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "invoices", label: "Contractor invoices" }, { value: "funds", label: "Funds" },
        { value: "budgets", label: "Budgets" }, { value: "arrears", label: "Arrears" }]} />
      {tab === "invoices" && <Invoices />}
      {tab === "funds" && dev.data && <Funds dev={dev.data} pid={pid} />}
      {tab === "budgets" && dev.data && <Budgets dev={dev.data} pid={pid} />}
      {tab === "arrears" && <Arrears pid={pid} />}
    </div>
  );
}
