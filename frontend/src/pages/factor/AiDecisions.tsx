import { useState } from "react";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { dateTime, humanize, money } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Field, Modal, PageHeader, Select, Stat, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { AGENT_NAMES, useDevelopmentId } from "./common";

interface Finding { code: string; level: "ok" | "warn" | "person" | "block"; message: string; reference: string | null }
interface Summary { total: number; automatic: number; waiting: number; blocked: number; by_agent: Record<string, Record<string, number>>;
  limits: Record<string, string | number> | null }

const LEVEL_TONE: Record<Finding["level"], string> = { ok: "green", warn: "amber", person: "blue", block: "red" };

function DecisionDetail({ d, onClose }: { d: Row; onClose: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const [note, setNote] = useState("");
  const findings = ((d.compliance as { findings?: Finding[] } | null)?.findings ?? []);
  const decide = (kind: "approve" | "reject") => act.run(async () => {
    const a = await get<{ params_hash: string }>(`/approvals/${String(d.approval_id)}`);
    await post(`/approvals/${String(d.approval_id)}/${kind}`, { note: note || null, params_hash: a.params_hash });
    onClose();
  }, kind === "approve" ? "Approved: the decision has been applied" : "Rejected");
  const status = String(d.status);
  return (
    <Modal open onClose={onClose} title={String(d.summary)} footer={<>
      {status === "awaiting_approval" && d.approval_id && <>
        <Button variant="secondary" loading={act.pending} onClick={() => decide("reject")}>Reject</Button>
        <Button loading={act.pending} onClick={() => decide("approve")}>Approve</Button></>}
      {["applied", "approved", "blocked", "failed"].includes(status) && can("override_ai_decision") &&
        <Button variant="secondary" disabled={note.trim().length < 5} loading={act.pending}
          onClick={() => act.run(async () => { await post(`/ai-decisions/${String(d.id)}/override`, { note }); onClose(); }, "Marked as overridden")}>
          Override</Button>}
    </>}>
      <div className="flex flex-wrap gap-2 text-sm">
        <StatusBadge status={status} /><Badge>{AGENT_NAMES[String(d.agent)] ?? String(d.agent)}</Badge>
        <Badge tone={d.source === "model" ? "blue" : "slate"}>{d.source === "model" ? "AI judgement" : "Rules"}</Badge>
        {d.amount ? <Badge>{money(String(d.amount))}</Badge> : null}
        {d.confidence != null && <Badge>confidence {Math.round(Number(d.confidence) * 100)}%</Badge>}
      </div>
      <section><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Why</h3>
        <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">{((d.reasons as string[]) ?? []).map((r, i) => <li key={i}>{r}</li>)}</ul></section>
      <section><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Rules applied</h3>
        <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">{((d.rules as string[]) ?? []).map((r, i) => <li key={i}>{r}</li>)}</ul></section>
      <section><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Compliance check</h3>
        <ul className="mt-1 space-y-1.5 text-sm">{findings.map((f, i) => <li key={i} className="flex gap-2">
          <Badge tone={LEVEL_TONE[f.level]}>{f.level === "person" ? "needs a person" : f.level}</Badge>
          <span>{f.message}{f.reference ? <span className="text-slate-500"> ({f.reference})</span> : null}</span></li>)}</ul></section>
      {d.override_note ? <p className="text-sm text-slate-600">Override note: {String(d.override_note)}</p> : null}
      <p className="text-xs text-slate-500">{dateTime(String(d.created_at))}{d.model ? ` · ${String(d.model)}` : ""}</p>
      {(status === "awaiting_approval" || can("override_ai_decision")) &&
        <Field label="Note" hint="Recorded with your decision."><Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>}
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

export default function AiDecisions() {
  const pid = useDevelopmentId();
  const [status, setStatus] = useState("");
  const [agent, setAgent] = useState("");
  const [open, setOpen] = useState<Row | null>(null);
  const s = useGet<Summary>("ai-summary", "/ai-decisions/summary", { project_id: pid }, { enabled: !!pid });
  const q = useList("ai-decisions", "/ai-decisions", { project_id: pid, status: status || null, agent: agent || null, limit: 200 });
  const act = useAct();
  const run = (job: string, label: string) => act.run(() => post(`/ai-decisions/run/${job}?project_id=${pid}`), label);
  return (
    <div className="space-y-4">
      <PageHeader title="AI decisions" subtitle="Every decision the agents took, why, and the compliance check. Above your limits a person approves."
        actions={<div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => run("arrears", "Arrears checked")}>Check arrears now</Button>
          <Button size="sm" variant="secondary" onClick={() => run("renewals", "Insurance renewals checked")}>Check renewals</Button>
          <Button size="sm" variant="secondary" onClick={() => run("quote_deadlines", "Quote deadlines checked")}>Check quote deadlines</Button></div>} />
      <Feedback error={act.error} notice={act.notice} />
      {s.data && <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Decisions (30 days)" value={s.data.total} />
        <Stat label="Taken automatically" value={s.data.automatic} tone="green" />
        <Stat label="Waiting for you" value={s.data.waiting} tone={s.data.waiting ? "amber" : undefined} />
        <Stat label="Blocked by compliance" value={s.data.blocked} tone={s.data.blocked ? "red" : undefined} />
      </div>}
      {s.data?.limits && <Card title={`Limits from the Written Statement (v${String(s.data.limits.statement_version)})`}>
        <p className="text-sm text-slate-700">The AI may instruct repairs up to <b>{money(String(s.data.limits.delegated_authority_limit))}</b>
          {" "}(emergencies up to {money(String(s.data.limits.emergency_spend_limit))}). Above {money(String(s.data.limits.quotes_required_above))} it
          {" "}gets {String(s.data.limits.quotes_required)} quotes; above {money(String(s.data.limits.consultation_required_above))} homeowners are consulted.</p>
      </Card>}
      {s.data && !s.data.limits && <Card><p className="text-sm text-amber-800">No Written Statement of Services is published, so the agents take no decisions on their own. Publish one under Development.</p></Card>}
      <div className="flex flex-wrap gap-2">
        <Select className="w-48" value={status} onChange={(e) => setStatus(e.target.value)} placeholder="All statuses"
          options={["awaiting_approval", "applied", "approved", "rejected", "blocked", "overridden", "failed"].map((v) => ({ value: v, label: humanize(v) }))} />
        <Select className="w-56" value={agent} onChange={(e) => setAgent(e.target.value)} placeholder="All agents"
          options={Object.entries(AGENT_NAMES).filter(([k]) => k !== "compliance").map(([value, label]) => ({ value, label }))} />
      </div>
      <Card>
        <DataTable rows={q.rows} onRow={setOpen} empty="No decisions yet."
          columns={[{ key: "summary", label: "Decision" }, { key: "agent", label: "Agent", render: (r) => AGENT_NAMES[String(r.agent)] ?? String(r.agent) },
            { key: "source", label: "By", render: (r) => r.source === "model" ? "AI judgement" : "Rules" },
            { key: "amount", label: "Amount", render: (r) => r.amount ? money(String(r.amount)) : "—" },
            { key: "created_at", label: "When" }, { key: "status", label: "Status" }]} />
      </Card>
      {open && <DecisionDetail d={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
