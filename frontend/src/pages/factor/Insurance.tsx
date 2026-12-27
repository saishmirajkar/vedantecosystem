import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { date, humanize, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { PERILS, useDevelopmentId } from "./common";

interface Policy { id: string; insurer: string; policy_number: string; cover: string; sum_insured: string; premium: string; excess: string;
  start_date: string; end_date: string; status: string; current: boolean; valuation_date: string | null }

const NEXT: Record<string, string[]> = {
  reported: ["notified", "withdrawn"], notified: ["loss_adjuster", "approved", "declined"], loss_adjuster: ["approved", "declined"],
  approved: ["repairs", "settled"], repairs: ["settled"],
};

function ReportClaim() {
  const { unitId } = useAuth();
  const pid = useDevelopmentId();
  const act = useAct();
  const [f, setF] = useState({ peril: "escape_of_water", description: "", incident_date: todayISO() });
  return (
    <Card title="Report an insured incident">
      <p className="mb-2 text-sm text-slate-600">For damage to the common parts, e.g. a leak from a common pipe, storm damage to the roof or vandalism.
        The insurer decides whether to accept a claim. Keep photos and receipts.</p>
      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="What happened"><Select value={f.peril} onChange={(e) => setF({ ...f, peril: e.target.value })}
          options={PERILS.map((p) => ({ value: p, label: humanize(p) }))} /></Field>
        <Field label="When"><Input type="date" max={todayISO()} value={f.incident_date} onChange={(e) => setF({ ...f, incident_date: e.target.value })} /></Field>
      </div>
      <Field label="Description"><Textarea rows={3} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <Button disabled={f.description.length < 10} loading={act.pending} onClick={() => act.run(async () => {
        await post("/insurance/claims", { ...f, unit_id: unitId, project_id: unitId ? null : pid });
        setF({ ...f, description: "" });
      }, "Reported. The factor will notify the insurer.")}>Report</Button>
      <Feedback error={act.error} notice={act.notice} />
    </Card>
  );
}

function Claim({ c, staff, onClose }: { c: Row; staff: boolean; onClose: () => void }) {
  const act = useAct();
  const [f, setF] = useState({ note: "", insurer_reference: String(c.insurer_reference ?? ""), loss_adjuster: String(c.loss_adjuster ?? ""), settlement_amount: "" });
  const next = NEXT[String(c.status)] ?? [];
  return (
    <Modal open onClose={onClose} title={`${String(c.number)} · ${humanize(String(c.peril))}`}>
      <p className="text-sm">{String(c.description)}</p>
      <p className="text-xs text-slate-500">Incident {date(String(c.incident_date))} · estimate {money(String(c.estimated_cost ?? ""))} · excess {money(String(c.excess ?? ""))}</p>
      <ul className="space-y-1 text-sm">{((c.events as Row[]) ?? []).map((e, i) => <li key={i}><StatusBadge status={String(e.status)} /> {String(e.note ?? "")}
        <span className="text-xs text-slate-500"> {date(String(e.at))}</span></li>)}</ul>
      {staff && next.length > 0 && <>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Insurer reference"><Input value={f.insurer_reference} onChange={(e) => setF({ ...f, insurer_reference: e.target.value })} /></Field>
          <Field label="Loss adjuster"><Input value={f.loss_adjuster} onChange={(e) => setF({ ...f, loss_adjuster: e.target.value })} /></Field>
          <Field label="Settlement"><Input type="number" min={0} value={f.settlement_amount} onChange={(e) => setF({ ...f, settlement_amount: e.target.value })} /></Field>
          <Field label="Note"><Input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
        </div>
        <div className="flex flex-wrap gap-2">{next.map((s) => <Button key={s} size="sm" variant={s === "declined" || s === "withdrawn" ? "secondary" : "primary"}
          loading={act.pending} onClick={() => act.run(async () => {
            await post(`/insurance/claims/${String(c.id)}/move`, { status: s, note: f.note || null, insurer_reference: f.insurer_reference || null,
              loss_adjuster: f.loss_adjuster || null, settlement_amount: f.settlement_amount || null });
            onClose();
          }, "Updated; the homeowner has been told")}>{humanize(s)}</Button>)}</div></>}
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

function NewPolicy({ pid, renew, onClose }: { pid: string; renew: Policy | null; onClose: () => void }) {
  const act = useAct();
  const [f, setF] = useState({ insurer: renew?.insurer ?? "", broker: "", policy_number: "", sum_insured: renew?.sum_insured ?? "", premium: "",
    excess: renew?.excess ?? "250", start_date: renew ? renew.end_date : todayISO(), end_date: todayISO(365), valuation_date: renew?.valuation_date ?? "" });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <Modal open onClose={onClose} title={renew ? `Renew ${renew.policy_number}` : "Record buildings insurance policy"}
      footer={<Button loading={act.pending} onClick={() => act.run(async () => {
        const body = { ...f, broker: f.broker || null, valuation_date: f.valuation_date || null };
        if (renew) await post(`/insurance/policies/${renew.id}/renew`, body); else await post("/insurance/policies", { ...body, project_id: pid });
        onClose();
      }, "Saved")}>Save</Button>}>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Insurer"><Input value={f.insurer} onChange={set("insurer")} /></Field>
        <Field label="Broker"><Input value={f.broker} onChange={set("broker")} /></Field>
        <Field label="Policy number"><Input value={f.policy_number} onChange={set("policy_number")} /></Field>
        <Field label="Sum insured"><Input type="number" value={f.sum_insured} onChange={set("sum_insured")} /></Field>
        <Field label="Premium"><Input type="number" value={f.premium} onChange={set("premium")} /></Field>
        <Field label="Excess"><Input type="number" value={f.excess} onChange={set("excess")} /></Field>
        {!renew && <Field label="Start"><Input type="date" value={f.start_date} onChange={set("start_date")} /></Field>}
        <Field label="End"><Input type="date" value={f.end_date} onChange={set("end_date")} /></Field>
        <Field label="Last reinstatement valuation"><Input type="date" value={f.valuation_date} onChange={set("valuation_date")} /></Field>
      </div>
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

export default function Insurance() {
  const { can } = useAuth();
  const pid = useDevelopmentId();
  const staff = can("manage_insurance");
  const claims = useList("claims", "/insurance/claims", { project_id: staff ? pid : null });
  const dev = useGet<{ insurance: Policy[] }>("development", `/projects/${pid}/development`, undefined, { enabled: !!pid });
  const [open, setOpen] = useState<Row | null>(null);
  const [policy, setPolicy] = useState<"new" | Policy | null>(null);
  if (!pid) return <Empty>No development selected.</Empty>;
  return (
    <div className="space-y-4">
      <PageHeader title="Insurance" subtitle={staff ? "Common buildings insurance, renewals and claims. The Insurance agent opens likely claims from repair reports."
        : "The development's buildings insurance and your claims."}
        actions={staff ? <Button size="sm" onClick={() => setPolicy("new")}>Record policy</Button> : undefined} />
      <Card title="Policies">
        <DataTable rows={dev.data?.insurance as unknown as Row[] | undefined} empty="No policy recorded." columns={[
          { key: "insurer", label: "Insurer" }, { key: "policy_number", label: "Policy" }, { key: "sum_insured", label: "Sum insured", render: (r) => money(String(r.sum_insured)) },
          { key: "premium", label: "Premium", render: (r) => money(String(r.premium)) }, { key: "excess", label: "Excess", render: (r) => money(String(r.excess)) },
          { key: "end_date", label: "Ends" }, { key: "status", label: "Status" },
          ...(staff ? [{ key: "renew", label: "", render: (r: Row) => ["active", "renewing"].includes(String(r.status)) ?
            <Button size="sm" variant="secondary" onClick={() => setPolicy(r as unknown as Policy)}>Renew</Button> : null }] : [])]} />
      </Card>
      {can("report_insurance_claim") && !staff && <ReportClaim />}
      <Card title="Claims">
        <DataTable rows={claims.rows} onRow={setOpen} empty="No claims." columns={[{ key: "number", label: "Claim" },
          { key: "peril", label: "Peril", render: (r) => humanize(String(r.peril)) }, { key: "incident_date", label: "Incident" },
          { key: "estimated_cost", label: "Estimate", render: (r) => money(String(r.estimated_cost ?? "")) },
          { key: "insurer_reference", label: "Insurer ref" }, { key: "status", label: "Status" }]} />
      </Card>
      {open && <Claim c={open} staff={staff} onClose={() => setOpen(null)} />}
      {policy && <NewPolicy pid={pid} renew={policy === "new" ? null : policy} onClose={() => setPolicy(null)} />}
    </div>
  );
}
