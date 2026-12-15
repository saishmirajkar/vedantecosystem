/** Manager tools for work orders in this edition: assign an in-house technician or a vendor firm, and, because
 *  vendors have no login, record the vendor's visit time, start and completion on their behalf. */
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

/** Technicians and active vendors in one list. Values are "u:<user id>" or "v:<vendor id>". */
export function useAssignees() {
  const { projectId } = useAuth();
  const staff = useList<{ user_id: string; full_name: string; staff_type: string; open_jobs: number }>("staff", "/staff", { project_id: projectId });
  const vendors = useList<{ id: string; name: string; services: string[] }>("vendors", "/vendors", { active_only: true });
  const options = [
    ...(staff.rows ?? []).filter((s) => s.staff_type === "technician")
      .map((t) => ({ value: `u:${t.user_id}`, label: `${t.full_name} · technician (${t.open_jobs} open)` })),
    ...(vendors.rows ?? []).map((v) => ({ value: `v:${v.id}`, label: `${v.name} · vendor${v.services.length ? ` (${v.services.join(", ")})` : ""}` })),
  ];
  return { options };
}

export function parseAssignee(value: string): Assignee {
  if (value.startsWith("u:")) return { assignee_user_id: value.slice(2), vendor_id: null };
  if (value.startsWith("v:")) return { assignee_user_id: null, vendor_id: value.slice(2) };
  return { assignee_user_id: null, vendor_id: null };
}

export const isVendorJob = (w: Row) => Boolean(w.vendor_id) && !w.assignee_user_id;

/** Visit / started / done buttons for a vendor job, recorded by the manager. */
export function VendorSteps({ w, onDone }: { w: Row; onDone?: () => void }) {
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
  if (!isVendorJob(w)) return null;
  return (
    <div className="flex min-w-[11rem] flex-wrap items-center gap-1.5">
      {["assigned", "paused"].includes(s) && <>
        <Button size="sm" variant="secondary" onClick={() => setVisit(true)}>{w.scheduled_start ? "Change visit" : "Set visit"}</Button>
        <Button size="sm" variant="secondary" loading={act.pending}
          onClick={() => run(() => post(`/work-orders/${id}/start`, {}), "Recorded: work started")}>Vendor started</Button>
      </>}
      {s === "in_progress" && <Button size="sm" onClick={() => setDone(true)}>Vendor finished</Button>}
      {!visit && !done && (act.error || act.notice) && <div className="basis-full"><Feedback error={act.error} notice={act.notice} /></div>}
      {visit && (
        <Modal open onClose={() => setVisit(false)} title={`Visit for ${String(w.number)}`}
          footer={<Button loading={act.pending} onClick={() => run(() => patch(`/work-orders/${id}`, { scheduled_start: localDateTime(day, hhmm) }),
            "Visit time saved. The resident has been told.", () => setVisit(false))}>Save visit</Button>}>
          <p className="text-sm text-slate-600">{String(w.vendor_name ?? "The vendor")} will visit. The resident sees this time on their request.</p>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Date"><Input type="date" min={todayISO()} value={day} onChange={(e) => setDay(e.target.value)} /></Field>
            <Field label="Time"><Input type="time" value={hhmm} onChange={(e) => setHhmm(e.target.value)} /></Field>
          </div>
          <Feedback error={act.error} notice={null} />
        </Modal>
      )}
      {done && (
        <Modal open onClose={() => setDone(false)} title={`${String(w.number)}: vendor finished`}
          footer={<Button disabled={notes.length < 3} loading={act.pending} onClick={() => run(() => post(`/work-orders/${id}/complete`, {
            completion_notes: notes, actual_cost: cost || null, after_photo_ids: photos }), "Recorded. The resident will be asked to confirm the fix.", () => setDone(false))}>
            Record as done</Button>}>
          <Field label="What the vendor did"><Textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
          <Field label="Vendor's bill (optional)" hint="Not shown to residents."><Input type="number" min={0} step="0.01" value={cost} onChange={(e) => setCost(e.target.value)} /></Field>
          <PhotoInput label="Photos from the vendor (optional)" unitId={w.unit_id ? String(w.unit_id) : null}
            projectId={String(w.project_id)} value={photos} onChange={setPhotos} />
          <Feedback error={act.error} notice={null} />
        </Modal>
      )}
    </div>
  );
}
