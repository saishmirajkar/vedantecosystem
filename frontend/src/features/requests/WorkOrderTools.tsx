/** Manager tools for work orders in this edition: every job goes to the in-house maintenance team or a vendor firm.
 *  Neither has a login, so the manager records the visit time, the start and the completion. */
import { useState } from "react";
import { patch, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { localDateTime, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Field, Input, Modal, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { PhotoInput } from "@/components/PhotoInput";

export interface Assignee { assignee_user_id: string | null; vendor_id: string | null }

interface Partner { vendor_id: string; name: string; kind: "in-house team" | "in-house staff" | "vendor"; services: string[]; open_jobs: number }

const skills = (p: Partner) => (p.services.length ? `, ${p.services.map((s) => s.replace(/_/g, " ")).join(", ")}` : "");

/** The in-house team, its named members, then active vendor firms, with open job counts. Values are "v:<id>".
 *  The manager adds people and firms on the Team & vendors page. */
export function useAssignees() {
  const { projectId } = useAuth();
  const partners = useList<Partner>("assignees", `/projects/${projectId ?? ""}/work-order-assignees`, undefined, { enabled: Boolean(projectId) });
  const options = (partners.rows ?? []).map((p) => ({
    value: `v:${p.vendor_id}`,
    label: p.kind === "in-house team" ? `${p.name}, anyone (${p.open_jobs} open)`
      : `${p.name} · ${p.kind === "vendor" ? "vendor" : "in-house"}${skills(p)} (${p.open_jobs} open)`,
  }));
  return { options };
}

export function parseAssignee(value: string): Assignee {
  if (value.startsWith("u:")) return { assignee_user_id: value.slice(2), vendor_id: null };
  if (value.startsWith("v:")) return { assignee_user_id: null, vendor_id: value.slice(2) };
  return { assignee_user_id: null, vendor_id: null };
}

/** Jobs the manager records: given to the in-house team or a vendor, not to a person with their own login. */
export const isRecordedJob = (w: Row) => Boolean(w.vendor_id) && !w.assignee_user_id;

/** Visit / started / finished buttons for a job the manager records. */
export function JobSteps({ w, onDone }: { w: Row; onDone?: () => void }) {
  const act = useAct();
  const [visit, setVisit] = useState(false);
  const [day, setDay] = useState(todayISO(1));
  const [hhmm, setHhmm] = useState("11:00");
  const [done, setDone] = useState(false);
  const [notes, setNotes] = useState("");
  const [cost, setCost] = useState("");
  const [photos, setPhotos] = useState<string[]>([]);
  const id = String(w.id);
  const s = String(w.status);
  const run = (fn: () => Promise<unknown>, msg: string, close?: () => void) =>
    act.run(async () => { await fn(); close?.(); onDone?.(); }, msg);
  if (!isRecordedJob(w)) return null;
  const who = String(w.vendor_name ?? (w.vendor_in_house ? "The in-house team" : "The vendor"));
  const billLabel = w.vendor_in_house ? "Cost of materials (optional)" : "Vendor's bill (optional)";
  return (
    <div className="flex min-w-[11rem] flex-wrap items-center gap-1.5">
      {["assigned", "paused"].includes(s) && <>
        <Button size="sm" variant="secondary" onClick={() => setVisit(true)}>{w.scheduled_start ? "Change visit" : "Set visit"}</Button>
        <Button size="sm" variant="secondary" loading={act.pending}
          onClick={() => run(() => post(`/work-orders/${id}/start`, {}), "Recorded: work started")}>Work started</Button>
      </>}
      {s === "in_progress" && <Button size="sm" onClick={() => setDone(true)}>Work finished</Button>}
      {!visit && !done && (act.error || act.notice) && <div className="basis-full"><Feedback error={act.error} notice={act.notice} /></div>}
      {visit && (
        <Modal open onClose={() => setVisit(false)} title={`Visit for ${String(w.number)}`}
          footer={<Button loading={act.pending} onClick={() => run(() => patch(`/work-orders/${id}`, { scheduled_start: localDateTime(day, hhmm) }),
            "Visit time saved. The resident has been told.", () => setVisit(false))}>Save visit</Button>}>
          <p className="text-sm text-slate-600">{who} will visit. The resident sees this time on their request.</p>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Date"><Input type="date" min={todayISO()} value={day} onChange={(e) => setDay(e.target.value)} /></Field>
            <Field label="Time"><Input type="time" value={hhmm} onChange={(e) => setHhmm(e.target.value)} /></Field>
          </div>
          <Feedback error={act.error} notice={null} />
        </Modal>
      )}
      {done && (
        <Modal open onClose={() => setDone(false)} title={`${String(w.number)}: work finished`}
          footer={<Button disabled={notes.length < 3} loading={act.pending} onClick={() => run(() => post(`/work-orders/${id}/complete`, {
            completion_notes: notes, actual_cost: cost || null, after_photo_ids: photos }), "Recorded. The resident will be asked to confirm the fix.", () => setDone(false))}>
            Record as done</Button>}>
          <Field label="What was done"><Textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
          <Field label={billLabel} hint="Not shown to residents."><Input type="number" min={0} step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} /></Field>
          <PhotoInput label="Photos (optional)" unitId={w.unit_id ? String(w.unit_id) : null}
            projectId={String(w.project_id)} value={photos} onChange={setPhotos} />
          <Feedback error={act.error} notice={null} />
        </Modal>
      )}
    </div>
  );
}
