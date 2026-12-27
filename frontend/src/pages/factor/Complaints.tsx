import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { date, dateTime, humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Field, Input, Modal, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { useDevelopmentId } from "./common";

function Detail({ c, staff, mine, onClose }: { c: Row; staff: boolean; mine: boolean; onClose: () => void }) {
  const act = useAct();
  const [text, setText] = useState("");
  const status = String(c.status);
  const canRespond = staff && ["open", "acknowledged", "escalated"].includes(status);
  const canEscalate = mine && status === "responded" && Number(c.stage) === 1;
  return (
    <Modal open onClose={onClose} title={`${String(c.number)} · ${String(c.subject)}`} footer={<>
      {canRespond && <Button disabled={text.length < 20} loading={act.pending} onClick={() => act.run(async () => {
        await post(`/complaints/${String(c.id)}/respond`, { response: text }); onClose(); }, "Response sent")}>
        Send stage {String(c.stage)} response</Button>}
      {canEscalate && <Button disabled={text.length < 10} loading={act.pending} onClick={() => act.run(async () => {
        await post(`/complaints/${String(c.id)}/escalate`, { reason: text }); onClose(); }, "Escalated to stage 2")}>Escalate to stage 2</Button>}
    </>}>
      <div className="flex flex-wrap gap-2"><StatusBadge status={status} /><Badge>Stage {String(c.stage)}</Badge><Badge>{humanize(String(c.category))}</Badge></div>
      <p className="whitespace-pre-line text-sm">{String(c.description)}</p>
      <p className="text-xs text-slate-500">Received {dateTime(String(c.received_at))} · acknowledge by {date(String(c.ack_due))} · respond by {date(String(c.response_due))}</p>
      <ul className="space-y-1.5 text-sm">{((c.events as Row[]) ?? []).map((e, i) => <li key={i} className="rounded-xl bg-cell px-3 py-2">
        <StatusBadge status={String(e.status)} /> <span className="text-xs text-slate-500">{dateTime(String(e.at))}</span>
        {e.note ? <p className="mt-1 whitespace-pre-line">{String(e.note)}</p> : null}</li>)}</ul>
      {c.response ? <div className="rounded-xl bg-emerald-50 px-3 py-2 text-sm"><b>Our response</b><p className="whitespace-pre-line">{String(c.response)}</p></div> : null}
      {(canRespond || canEscalate) && <Field label={canRespond ? "Response" : "Why you are not satisfied"}
        hint={canRespond && Number(c.stage) === 2 ? "This is the final response. The homeowner is told they may apply to the First-tier Tribunal for Scotland." : undefined}>
        <Textarea rows={5} value={text} onChange={(e) => setText(e.target.value)} /></Field>}
      <Feedback error={act.error} notice={act.notice} />
    </Modal>
  );
}

export default function Complaints() {
  const { can, unitId, me } = useAuth();
  const pid = useDevelopmentId();
  const staff = can("manage_complaints");
  const [status, setStatus] = useState("");
  const rows = useList("complaints", "/complaints", { project_id: staff ? pid : null, status: status || null });
  const act = useAct();
  const [open, setOpen] = useState<Row | null>(null);
  const [f, setF] = useState({ subject: "", description: "", category: "service" });
  return (
    <div className="space-y-4">
      <PageHeader title="Complaints" subtitle={staff ? "The Communication agent acknowledges each complaint and lists the points your response must cover."
        : "Our complaints procedure has two stages. If you are still unhappy after stage 2 you may apply to the First-tier Tribunal for Scotland (Housing and Property Chamber)."} />
      {can("raise_complaint") && !staff && <Card title="Make a complaint">
        <div className="grid gap-2 sm:grid-cols-2">
          <Field label="Subject"><Input value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} /></Field>
          <Field label="About"><Select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}
            options={["service", "charges", "repairs", "contractor", "communication"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
        </div>
        <Field label="What went wrong"><Textarea rows={4} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        <Button disabled={f.subject.length < 3 || f.description.length < 10} loading={act.pending} onClick={() => act.run(async () => {
          await post("/complaints", { ...f, unit_id: unitId, project_id: unitId ? null : pid });
          setF({ subject: "", description: "", category: "service" });
        }, "Complaint received")}>Send complaint</Button>
        <Feedback error={act.error} notice={act.notice} />
      </Card>}
      <Card title={staff ? "Complaints" : "Your complaints"} actions={<Select className="w-40" value={status} onChange={(e) => setStatus(e.target.value)} placeholder="All"
        options={["open", "acknowledged", "responded", "escalated", "closed"].map((v) => ({ value: v, label: humanize(v) }))} />}>
        <DataTable rows={rows.rows} onRow={setOpen} empty="No complaints." columns={[{ key: "number", label: "Ref" }, { key: "subject", label: "Subject" },
          { key: "category", label: "About", render: (r) => humanize(String(r.category)) }, { key: "stage", label: "Stage" },
          { key: "response_due", label: "Respond by" }, { key: "status", label: "Status" }]} />
      </Card>
      {open && <Detail c={open} staff={staff} mine={!staff || open.raised_by === me?.id} onClose={() => setOpen(null)} />}
    </div>
  );
}
