import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { humanize, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, Stat, Tabs } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { Qr } from "@/components/Qr";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function Staff({ unitId }: { unitId: string }) {
  const q = useList("staff", "/domestic-staff", { unit_id: unitId });
  const [f, setF] = useState({ full_name: "", staff_role: "maid", phone: "", start_time: "08:00", end_time: "11:00", working_days: [0, 1, 2, 3, 4, 5] });
  const [created, setCreated] = useState<Row | null>(null);
  const act = useAct();
  const toggle = (d: number) => setF({ ...f, working_days: f.working_days.includes(d) ? f.working_days.filter((x) => x !== d) : [...f.working_days, d].sort() });
  return (
    <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
      <Card title="Add domestic staff">
        <div className="space-y-3">
          <Field label="Name"><Input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
          <Field label="Role"><Select value={f.staff_role} onChange={(e) => setF({ ...f, staff_role: e.target.value })}
            options={["maid", "cook", "driver", "nanny", "attendant", "cleaner", "other"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <Field label="Phone (optional)"><Input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
          <div className="flex flex-wrap gap-1">{DAYS.map((d, i) => (
            <button key={d} type="button" onClick={() => toggle(i)} aria-pressed={f.working_days.includes(i)}
              className={`rounded-full px-3 py-1.5 text-xs font-medium ${f.working_days.includes(i) ? "bg-ink text-white" : "bg-white ring-1 ring-black/10"}`}>{d}</button>))}</div>
          <div className="grid grid-cols-2 gap-2">
            <Field label="From"><Input type="time" value={f.start_time} onChange={(e) => setF({ ...f, start_time: e.target.value })} /></Field>
            <Field label="Until"><Input type="time" value={f.end_time} onChange={(e) => setF({ ...f, end_time: e.target.value })} /></Field>
          </div>
          <Button disabled={!f.full_name} loading={act.pending} onClick={() => act.run(async () => {
            setCreated(await post<Row>("/domestic-staff", { ...f, unit_id: unitId, phone: f.phone || null }, true));
            setF({ ...f, full_name: "", phone: "" });
          }, "Staff added")}>Add</Button>
          <Feedback error={act.error} notice={null} />
        </div>
      </Card>
      <Card title="Your staff">
        <DataTable rows={q.rows} empty="No domestic staff registered."
          columns={[{ key: "full_name", label: "Name" }, { key: "staff_role", label: "Role" },
            { key: "working_days", label: "Days", render: (s) => (s.working_days as number[]).map((d) => DAYS[d]).join(" ") },
            { key: "hours", label: "Hours", render: (s) => `${String(s.start_time ?? "").slice(0, 5)}–${String(s.end_time ?? "").slice(0, 5)}` },
            { key: "status", label: "Status" },
            { key: "x", label: "", render: (s) => {
              const id = String(s.link_id);
              return <div className="flex gap-1">
                {s.status === "active" && <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/domestic-staff/links/${id}/suspend`), "Gate access suspended")}>Suspend</Button>}
                {s.status === "suspended" && <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/domestic-staff/links/${id}/resume`), "Gate access restored")}>Resume</Button>}
                {s.status !== "revoked" && <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/domestic-staff/links/${id}/revoke`), "Removed")}>Remove</Button>}
              </div>;
            } }]} />
      </Card>
      {created && (
        <Modal open onClose={() => setCreated(null)} title="Gate code">
          <p className="text-sm">Give this code to <strong>{String(created.full_name)}</strong> for daily entry at the gate.</p>
          <div className="flex flex-col items-center gap-2 py-2">
            {created.gate_token ? <Qr value={String(created.gate_token)} /> : null}
            <p className="font-figure text-[52px] leading-none tracking-[0.12em]">{String(created.gate_code ?? "")}</p>
          </div>
        </Modal>
      )}
    </div>
  );
}

function Reminders({ unitId }: { unitId: string }) {
  const q = useList("reminders", "/household-reminders", { unit_id: unitId });
  const [f, setF] = useState({ title: "", reminder_type: "general", due_date: todayISO(30), recurrence: "none" });
  const act = useAct();
  return (
    <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
      <Card title="New reminder">
        <div className="space-y-3">
          <Field label="Title"><Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Type"><Select value={f.reminder_type} onChange={(e) => setF({ ...f, reminder_type: e.target.value })}
            options={["general", "insurance", "warranty", "service", "document", "payment"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <Field label="Due"><Input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} /></Field>
          <Field label="Repeats"><Select value={f.recurrence} onChange={(e) => setF({ ...f, recurrence: e.target.value })}
            options={["none", "monthly", "quarterly", "yearly"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <Button disabled={!f.title} loading={act.pending} onClick={() => act.run(async () => {
            await post("/household-reminders", { ...f, unit_id: unitId }); setF({ ...f, title: "" }); }, "Reminder added")}>Add</Button>
          <Feedback error={act.error} notice={act.notice} />
        </div>
      </Card>
      <Card title="Reminders">
        <DataTable rows={q.rows} empty="No reminders."
          columns={[{ key: "title", label: "Title" }, { key: "reminder_type", label: "Type" }, { key: "due_date", label: "Due" },
            { key: "recurrence", label: "Repeats" }, { key: "status", label: "Status" },
            { key: "x", label: "", render: (r) => r.status === "active" ? <div className="flex gap-1">
              <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/household-reminders/${String(r.id)}/done`), "Marked done")}>Done</Button>
              <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/household-reminders/${String(r.id)}/dismiss`), "Dismissed")}>Dismiss</Button>
            </div> : null }]} />
      </Card>
    </div>
  );
}

function Members({ unitId }: { unitId: string }) {
  const hh = useList("households", "/households/mine");
  const mine = (hh.rows ?? []).find((h) => h.unit_id === unitId);
  const members = useList("members", `/households/${String(mine?.id)}/members`, undefined, { enabled: !!mine });
  if (!mine) return <Empty>No active household for this unit.</Empty>;
  return (
    <Card title={String(mine.name ?? "Household")}>
      <DataTable rows={members.rows} empty="No members."
        columns={[{ key: "full_name", label: "Name" }, { key: "relation", label: "Relation" }, { key: "member_type", label: "Type" },
          { key: "from_date", label: "Since" }]} />
      <p className="mt-3 text-xs text-slate-500">Identity documents are never stored here. Ask the office to update ownership or tenancy records.</p>
    </Card>
  );
}

export default function ResidentHousehold() {
  const { unitId } = useAuth();
  const [tab, setTab] = useState<"staff" | "reminders" | "members">("staff");
  const overview = useList<{ unit_id: string; counts: Record<string, number> }>("hh-overview", "/household/overview");
  const counts = (overview.rows ?? []).find((o) => o.unit_id === unitId)?.counts;
  if (!unitId) return <Empty>No unit linked.</Empty>;
  return (
    <div>
      <PageHeader title="Household" subtitle="Your family, domestic staff, vehicles, pets and reminders." />
      {counts && <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
        {Object.entries(counts).map(([k, v]) => <Stat key={k} label={humanize(k)} value={v} />)}</div>}
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "staff", label: "Domestic staff" }, { value: "reminders", label: "Reminders" }, { value: "members", label: "Members" }]} />
      {tab === "staff" && <Staff unitId={unitId} />}
      {tab === "reminders" && <Reminders unitId={unitId} />}
      {tab === "members" && <Members unitId={unitId} />}
    </div>
  );
}
