import { useState } from "react";
import { post } from "@/lib/api";
import { useList, type Row } from "@/lib/data";
import { humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, Empty, Field, Input, Modal, PageHeader, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { PhotoInput } from "@/components/PhotoInput";

function needsVisitCode(w: Row) {
  return Boolean(w.unit_id) && w.source === "request" && !w.visit_confirmed_at;
}

function Job({ w }: { w: Row }) {
  const act = useAct();
  const [code, setCode] = useState("");
  const [completing, setCompleting] = useState(false);
  const [notes, setNotes] = useState("");
  const [cost, setCost] = useState("");
  const [photos, setPhotos] = useState<string[]>([]);
  const photoNeeded = Boolean(w.unit_id) && w.source === "request";
  const id = String(w.id);
  const s = String(w.status);
  return (
    <Card title={`${String(w.number)} · ${String(w.title)}`} actions={<StatusBadge status={s} />}>
      <p className="text-sm text-slate-600">{w.unit_number ? `Unit ${String(w.unit_number)}` : String(w.asset_name ?? "Common area")}
        {" · "}<Badge tone={w.priority === "urgent" ? "red" : w.priority === "high" ? "amber" : "slate"}>{humanize(String(w.priority))}</Badge></p>
      {w.scope ? <p className="mt-1 text-sm">{String(w.scope)}</p> : null}
      <div className="mt-3 flex flex-wrap items-end gap-2">
        {["assigned", "paused"].includes(s) && needsVisitCode(w) && <>
          <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/work-orders/${id}/visit-otp`), "Visit code sent to the resident")}>Send visit code</Button>
          <Field label="Resident's code"><Input className="w-28" inputMode="numeric" value={code} onChange={(e) => setCode(e.target.value)} /></Field>
        </>}
        {["assigned", "paused"].includes(s) && <Button size="sm" disabled={needsVisitCode(w) && !code}
          onClick={() => act.run(() => post(`/work-orders/${id}/start`, { visit_otp: code || null }), "Job started")}>Start</Button>}
        {s === "in_progress" && <>
          <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/work-orders/${id}/pause`, { note: "Paused" }), "Paused")}>Pause</Button>
          <Button size="sm" onClick={() => setCompleting(true)}>Complete</Button>
        </>}
      </div>
      <div className="mt-2"><Feedback error={act.error} notice={act.notice} /></div>
      {completing && (
        <Modal open onClose={() => setCompleting(false)} title={`Complete ${String(w.number)}`}
          footer={<Button disabled={notes.length < 3 || (photoNeeded && photos.length === 0)} loading={act.pending} onClick={() => act.run(async () => {
            await post(`/work-orders/${id}/complete`, { completion_notes: notes, actual_cost: cost || null, after_photo_ids: photos }); setCompleting(false);
          }, "Completed. The resident will be asked to confirm.")}>Mark complete</Button>}>
          <Field label="What was done"><Textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
          <Field label="Actual cost (optional)"><Input type="number" min={0} step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} /></Field>
          <PhotoInput label={photoNeeded ? "After photo (required for in-unit repairs)" : "Photos (optional)"}
            unitId={w.unit_id ? String(w.unit_id) : null} projectId={String(w.project_id)} value={photos} onChange={setPhotos} />
          <Feedback error={act.error} notice={null} />
        </Modal>
      )}
    </Card>
  );
}

export default function TechnicianJobs() {
  const jobs = useList("jobs", "/technician/jobs", undefined, { refetchInterval: 60_000 });
  return (
    <div className="space-y-3">
      <PageHeader title="My jobs" subtitle="Assigned work, most urgent first." />
      {(jobs.rows ?? []).map((w) => <Job key={String(w.id)} w={w} />)}
      {jobs.rows?.length === 0 && <Empty>No open jobs. Nice work.</Empty>}
    </div>
  );
}
