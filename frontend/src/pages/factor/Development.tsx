import { useState } from "react";
import { del, post, api } from "@/lib/api";
import { useGet, useList } from "@/lib/data";
import { date, humanize, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, Spinner, Stat, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { useDevelopmentId } from "./common";

interface Statement { version: number; effective_from: string; services_text: string; management_fee: string; fee_frequency: string;
  delegated_authority_limit: string; emergency_spend_limit: string; quotes_required_above: string; quotes_required: number;
  consultation_required_above: string; emergency_response_hours: number; urgent_response_days: number; routine_response_days: number;
  complaint_ack_days: number; complaint_stage1_days: number; complaint_stage2_days: number; invoice_tolerance_percent: string;
  debt_steps: { step: string; label: string; days_overdue: number; needs_person?: boolean }[]; insurance_summary: string | null }
type Group = { id: string; code: string; name: string; deed_reference: string | null; flats: number; my_share?: string | null;
  shares?: { unit_id: string; share: string }[] };
interface Dev {
  statement: Statement | null;
  responsibilities: { id: string; item: string; responsibility: string; deed_reference: string; explanation: string | null; keywords: string[] | null }[];
  cost_groups: Group[];
  funds: { id: string; name: string; kind: string; balance: string; target_balance: string | null }[];
  budgets: { id: string; label: string; status: string; period_start: string; period_end: string; explanation: string | null;
    total_budget: string; total_spent: string; lines: { category: string; budget: string; spent: string; explanation: string | null }[] }[];
  insurance: { id: string; insurer: string; policy_number: string; cover: string; sum_insured: string; premium: string; excess: string;
    start_date: string; end_date: string; status: string; current: boolean }[];
  can_manage: boolean;
}

const pct = (s: string) => `${(Number(s) * 100).toFixed(2)}%`;

function StatementForm({ pid, current, onClose }: { pid: string; current: Statement | null; onClose: () => void }) {
  const act = useAct();
  const [f, setF] = useState({
    effective_from: todayISO(), services_text: current?.services_text ?? "", management_fee: current?.management_fee ?? "0",
    fee_frequency: current?.fee_frequency ?? "quarterly", delegated_authority_limit: current?.delegated_authority_limit ?? "500",
    emergency_spend_limit: current?.emergency_spend_limit ?? "1000", quotes_required_above: current?.quotes_required_above ?? "1000",
    quotes_required: String(current?.quotes_required ?? 2), consultation_required_above: current?.consultation_required_above ?? "5000",
    emergency_response_hours: String(current?.emergency_response_hours ?? 4), urgent_response_days: String(current?.urgent_response_days ?? 3),
    routine_response_days: String(current?.routine_response_days ?? 20), complaint_ack_days: String(current?.complaint_ack_days ?? 5),
    complaint_stage1_days: String(current?.complaint_stage1_days ?? 20), complaint_stage2_days: String(current?.complaint_stage2_days ?? 20),
    invoice_tolerance_percent: current?.invoice_tolerance_percent ?? "5", insurance_summary: current?.insurance_summary ?? "",
  });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const num = (k: keyof typeof f, label: string, hint?: string) =>
    <Field label={label} hint={hint}><Input type="number" min={0} step="any" value={f[k]} onChange={set(k)} /></Field>;
  return (
    <Modal open onClose={onClose} title={current ? `Publish version ${current.version + 1}` : "Publish the Written Statement of Services"}
      footer={<Button loading={act.pending} onClick={() => act.run(async () => {
        await post("/service-statements", { ...f, project_id: pid, quotes_required: Number(f.quotes_required),
          emergency_response_hours: Number(f.emergency_response_hours), urgent_response_days: Number(f.urgent_response_days),
          routine_response_days: Number(f.routine_response_days), complaint_ack_days: Number(f.complaint_ack_days),
          complaint_stage1_days: Number(f.complaint_stage1_days), complaint_stage2_days: Number(f.complaint_stage2_days),
          debt_steps: current?.debt_steps ?? [], insurance_summary: f.insurance_summary || null });
        onClose();
      }, "Published. Homeowners have been told.")}>Publish</Button>}>
      <p className="text-sm text-slate-600">These limits are what the AI agents may do without asking a person. Homeowners are notified of every new version.
        Have your compliance lead check the wording against the Code of Conduct.</p>
      <Field label="Services provided"><Textarea rows={4} value={f.services_text} onChange={set("services_text")} /></Field>
      <div className="grid grid-cols-2 gap-2">
        {num("management_fee", "Management fee (per flat)")}
        <Field label="Charged"><Select value={f.fee_frequency} onChange={set("fee_frequency")}
          options={["monthly", "quarterly", "annual"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
        {num("delegated_authority_limit", "Delegated authority", "Per repair, without asking owners")}
        {num("emergency_spend_limit", "Emergency limit")}
        {num("quotes_required_above", "Quotes needed above")}
        {num("quotes_required", "Number of quotes")}
        {num("consultation_required_above", "Consult owners above")}
        {num("invoice_tolerance_percent", "Invoice tolerance %", "Over the instructed price")}
        {num("emergency_response_hours", "Emergency response (hours)")}
        {num("urgent_response_days", "Urgent response (working days)")}
        {num("routine_response_days", "Routine response (working days)")}
        {num("complaint_ack_days", "Acknowledge complaints (days)")}
        {num("complaint_stage1_days", "Stage 1 response (days)")}
        {num("complaint_stage2_days", "Stage 2 response (days)")}
      </div>
      <Field label="Insurance summary"><Textarea rows={2} value={f.insurance_summary} onChange={set("insurance_summary")} /></Field>
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

function SharesEditor({ pid, group, onClose }: { pid: string; group: Group | null; onClose: () => void }) {
  const units = useList<{ id: string; unit_number: string }>("units", "/units", { project_id: pid, page_size: 200 });
  const act = useAct();
  const [meta, setMeta] = useState({ code: "", name: "", deed_reference: "" });
  const [shares, setShares] = useState<Record<string, string>>(() =>
    Object.fromEntries((group?.shares ?? []).map((s) => [s.unit_id, String(Number(s.share) * 100)])));
  const total = Object.values(shares).reduce((a, v) => a + (Number(v) || 0), 0);
  const equal = () => { const n = units.rows?.length ?? 0; if (n) setShares(Object.fromEntries(units.rows!.map((u) => [u.id, String(100 / n)]))); };
  const body = () => Object.entries(shares).filter(([, v]) => Number(v) > 0).map(([unit_id, v]) => ({ unit_id, share: (Number(v) / 100).toFixed(6) }));
  return (
    <Modal open onClose={onClose} title={group ? `Shares · ${group.name}` : "New cost group"}
      footer={<Button disabled={Math.abs(total - 100) > 0.01} loading={act.pending} onClick={() => act.run(async () => {
        if (group) await api(`/cost-groups/${group.id}/shares`, { method: "PUT", body: { shares: body() } });
        else await post("/cost-groups", { project_id: pid, ...meta, deed_reference: meta.deed_reference || null, shares: body() });
        onClose();
      }, "Saved")}>Save</Button>}>
      {!group && <div className="grid grid-cols-2 gap-2">
        <Field label="Name"><Input value={meta.name} onChange={(e) => setMeta({ ...meta, name: e.target.value })} placeholder="Block 1 common stair" /></Field>
        <Field label="Code" hint="lower case, e.g. block_1"><Input value={meta.code} onChange={(e) => setMeta({ ...meta, code: e.target.value })} /></Field>
        <div className="col-span-2"><Field label="Title-deed reference"><Input value={meta.deed_reference} onChange={(e) => setMeta({ ...meta, deed_reference: e.target.value })} placeholder="Deed of Conditions, clause 4" /></Field></div>
      </div>}
      <div className="flex items-center justify-between text-sm"><span>Shares from the title deeds, in percent. Total: <b className={Math.abs(total - 100) > 0.01 ? "text-red-700" : "text-emerald-700"}>{total.toFixed(2)}%</b></span>
        <Button size="sm" variant="secondary" onClick={equal}>Equal shares</Button></div>
      {!units.rows ? <Spinner /> : <div className="grid grid-cols-2 gap-2">{units.rows.map((u) => (
        <Field key={u.id} label={u.unit_number}><Input type="number" min={0} max={100} step="any" value={shares[u.id] ?? ""}
          onChange={(e) => setShares({ ...shares, [u.id]: e.target.value })} /></Field>))}</div>}
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

function DeedItemForm({ pid, groups, onClose }: { pid: string; groups: Group[]; onClose: () => void }) {
  const act = useAct();
  const [f, setF] = useState({ item: "", keywords: "", responsibility: "communal", cost_group_id: "", deed_reference: "", explanation: "" });
  return (
    <Modal open onClose={onClose} title="Add a title-deed item" footer={<Button loading={act.pending} onClick={() => act.run(async () => {
      await post("/deed-responsibilities", { project_id: pid, ...f, cost_group_id: f.cost_group_id || null, explanation: f.explanation || null,
        keywords: f.keywords.split(",").map((k) => k.trim()).filter(Boolean) });
      onClose();
    }, "Added")}>Add</Button>}>
      <Field label="Item"><Input value={f.item} onChange={(e) => setF({ ...f, item: e.target.value })} placeholder="Roof and chimneys" /></Field>
      <Field label="Words homeowners use" hint="Comma separated. The Maintenance agent matches repair reports against these.">
        <Input value={f.keywords} onChange={(e) => setF({ ...f, keywords: e.target.value })} placeholder="roof, slate, chimney" /></Field>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Responsibility"><Select value={f.responsibility} onChange={(e) => setF({ ...f, responsibility: e.target.value })}
          options={[{ value: "communal", label: "Communal (shared)" }, { value: "homeowner", label: "Homeowner's own" }]} /></Field>
        <Field label="Cost group"><Select value={f.cost_group_id} onChange={(e) => setF({ ...f, cost_group_id: e.target.value })} placeholder="—"
          options={groups.map((g) => ({ value: g.id, label: g.name }))} /></Field>
      </div>
      <Field label="Title-deed reference"><Input value={f.deed_reference} onChange={(e) => setF({ ...f, deed_reference: e.target.value })} placeholder="Deed of Conditions, clause 5(a)" /></Field>
      <Field label="Plain explanation"><Textarea rows={2} value={f.explanation} onChange={(e) => setF({ ...f, explanation: e.target.value })} /></Field>
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

export default function Development() {
  const pid = useDevelopmentId();
  const dev = useGet<Dev>("development", `/projects/${pid}/development`, undefined, { enabled: !!pid });
  const [modal, setModal] = useState<"statement" | "group" | "deed" | Group | null>(null);
  const act = useAct();
  if (!pid) return <Empty>No development selected.</Empty>;
  if (!dev.data) return <Spinner />;
  const d = dev.data;
  const st = d.statement;
  const staff = d.can_manage;
  const pol = d.insurance.find((p) => p.current);
  return (
    <div className="space-y-4">
      <PageHeader title="Development" subtitle={staff ? "Title deeds, the Written Statement of Services, funds, budgets and insurance."
        : "What we do for your development, what you are responsible for, and how the money is spent."}
        actions={staff ? <div className="flex gap-2"><Button size="sm" onClick={() => setModal("statement")}>{st ? "Publish new version" : "Publish statement"}</Button></div> : undefined} />
      <Feedback error={act.error} notice={act.notice} />
      {!st ? <Card><p className="text-sm text-amber-800">No Written Statement of Services has been published yet.</p></Card> : <>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Management fee" value={money(st.management_fee)} hint={humanize(st.fee_frequency)} />
          <Stat label="Spending without asking owners" value={money(st.delegated_authority_limit)} hint="per repair" />
          <Stat label="Quotes" value={`${st.quotes_required} above ${money(st.quotes_required_above)}`} />
          <Stat label="Owners consulted above" value={money(st.consultation_required_above)} />
        </div>
        <Card title={`Written Statement of Services · version ${st.version}`} actions={<span className="text-xs text-slate-500">from {date(st.effective_from)}</span>}>
          <p className="whitespace-pre-line text-sm text-slate-700">{st.services_text || "—"}</p>
          <div className="mt-3 grid gap-3 text-sm sm:grid-cols-3">
            <div><b>Repairs</b><br />Emergency: within {st.emergency_response_hours} hours<br />Urgent: {st.urgent_response_days} working days<br />Routine: {st.routine_response_days} working days</div>
            <div><b>Complaints</b><br />Acknowledged within {st.complaint_ack_days} working days<br />Stage 1 reply: {st.complaint_stage1_days} days<br />Stage 2 reply: {st.complaint_stage2_days} days</div>
            <div><b>Late payment</b><br />{st.debt_steps.map((s) => <span key={s.step}>{s.label} after {s.days_overdue} days<br /></span>)}</div>
          </div>
        </Card>
      </>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Who is responsible for what" actions={staff ? <Button size="sm" variant="secondary" onClick={() => setModal("deed")}>Add item</Button> : undefined}>
          <DataTable rows={d.responsibilities} empty="No title-deed items recorded yet." columns={[
            { key: "item", label: "Item" },
            { key: "responsibility", label: "Responsibility", render: (r) => <Badge tone={r.responsibility === "communal" ? "blue" : "amber"}>
              {r.responsibility === "communal" ? "Shared by owners" : "Your own"}</Badge> },
            { key: "deed_reference", label: "Title deeds" },
            ...(staff ? [{ key: "id", label: "", render: (r: Dev["responsibilities"][number]) => <Button size="sm" variant="ghost"
              onClick={() => act.run(() => del(`/deed-responsibilities/${r.id}`), "Removed")}>Remove</Button> }] : [])]} />
        </Card>
        <Card title={staff ? "Cost groups (title-deed shares)" : "Your shares"} actions={staff ? <Button size="sm" variant="secondary" onClick={() => setModal("group")}>New group</Button> : undefined}>
          <DataTable rows={staff ? d.cost_groups : d.cost_groups.filter((g) => g.my_share)} empty="No cost groups yet." onRow={staff ? (g) => setModal(g) : undefined} columns={[
            { key: "name", label: "Group" }, { key: "deed_reference", label: "Title deeds" },
            staff ? { key: "flats", label: "Flats" } : { key: "my_share", label: "Your share", render: (g) => g.my_share ? pct(g.my_share) : "—" }]} />
        </Card>
        <Card title="Maintenance funds">
          <DataTable rows={d.funds} empty="No funds." columns={[{ key: "name", label: "Fund" }, { key: "kind", label: "Type" },
            { key: "balance", label: "Balance", render: (f) => money(f.balance) },
            { key: "target_balance", label: "Target", render: (f) => money(f.target_balance) }]} />
        </Card>
        <Card title="Buildings insurance">
          {pol ? <div className="space-y-1 text-sm"><p><b>{pol.insurer}</b> · policy {pol.policy_number}</p><p>{pol.cover}</p>
            <p>Sum insured {money(pol.sum_insured)} · premium {money(pol.premium)} · excess {money(pol.excess)}</p>
            <p>{date(pol.start_date)} to {date(pol.end_date)}</p>{st?.insurance_summary && <p className="text-slate-600">{st.insurance_summary}</p>}</div>
            : <Empty>No current policy recorded.</Empty>}
        </Card>
      </div>
      {d.budgets.map((b) => (
        <Card key={b.id} title={`Budget ${b.label}`} actions={<Badge tone={b.status === "approved" ? "green" : "amber"}>{humanize(b.status)}</Badge>}>
          {b.explanation && <p className="mb-2 text-sm text-slate-700">{b.explanation}</p>}
          <p className="mb-2 text-sm">Spent <b>{money(b.total_spent)}</b> of {money(b.total_budget)} ({date(b.period_start)} to {date(b.period_end)})</p>
          <DataTable rows={b.lines.map((l, i) => ({ ...l, id: i }))} columns={[{ key: "category", label: "What", render: (l) => humanize(String(l.category)) },
            { key: "budget", label: "Budget", render: (l) => money(String(l.budget)) }, { key: "spent", label: "Spent", render: (l) => money(String(l.spent)) },
            { key: "explanation", label: "Why" }]} />
        </Card>))}
      {modal === "statement" && <StatementForm pid={pid} current={st} onClose={() => setModal(null)} />}
      {modal === "deed" && <DeedItemForm pid={pid} groups={d.cost_groups} onClose={() => setModal(null)} />}
      {modal === "group" && <SharesEditor pid={pid} group={null} onClose={() => setModal(null)} />}
      {modal && typeof modal === "object" && <SharesEditor pid={pid} group={modal} onClose={() => setModal(null)} />}
    </div>
  );
}
