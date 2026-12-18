import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { date, dateTime, humanize, localDateTime, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, StatusBadge, Tabs, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { dayCount, entriesLabel, isSeveralDay, passWindowLabel, severalDayBody, severalDayProblem } from "@/features/visitors/passWindow";
import { Qr } from "@/components/Qr";

type Tab = "notices" | "events" | "polls" | "amenities" | "visitors" | "incidents";

function Notices({ projectId }: { projectId: string }) {
  const q = useList("notices", "/notices", { project_id: projectId });
  const act = useAct();
  return (
    <div className="space-y-3">
      {(q.rows ?? []).map((n) => (
        <Card key={String(n.id)} title={<span>{String(n.title)} {n.is_urgent ? <Badge tone="red">Urgent</Badge> : null}
          {n.is_pinned ? <Badge tone="blue">Pinned</Badge> : null}</span>}
          actions={!n.is_read ? <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/notices/${String(n.id)}/read`))}>Mark read</Button> : undefined}>
          <p className="whitespace-pre-wrap text-sm">{String(n.body)}</p>
          <p className="mt-2 text-xs text-slate-500">{dateTime(String(n.publish_at))} · {humanize(String(n.category))}</p>
        </Card>
      ))}
      {q.rows?.length === 0 && <Empty>No notices right now.</Empty>}
    </div>
  );
}

function Events({ projectId, unitId }: { projectId: string; unitId: string }) {
  const q = useList("events", "/events", { project_id: projectId, upcoming: true });
  const act = useAct();
  const [att, setAtt] = useState<Record<string, number>>({});
  return (
    <div className="space-y-3">
      <Feedback error={act.error} notice={act.notice} />
      {(q.rows ?? []).map((e) => {
        const id = String(e.id); const n = att[id] ?? 1; const fee = Number(e.fee ?? 0);
        const mine = e.my_rsvp as { response: string; attendees: number } | null;
        return (
          <Card key={id} title={String(e.title)} actions={<StatusBadge status={String(e.status)} />}>
            <p className="text-sm text-slate-600">{dateTime(String(e.starts_at))}{e.venue ? ` · ${String(e.venue)}` : ""} · {String(e.attending)} attending</p>
            {e.description ? <p className="mt-1 text-sm">{String(e.description)}</p> : null}
            {mine && <p className="mt-2 text-sm">Your RSVP: <strong>{humanize(mine.response)}</strong> ({mine.attendees})</p>}
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <Field label="Attendees"><Input type="number" min={1} max={20} value={n} className="w-24"
                onChange={(ev) => setAtt({ ...att, [id]: Number(ev.target.value) })} /></Field>
              <Button size="sm" loading={act.pending} onClick={() => act.run(() => post(`/events/${id}/rsvp`, {
                unit_id: unitId, response: "yes", attendees: n, expected_fee: fee ? (fee * n).toFixed(2) : null }), "RSVP saved")}>
                {fee ? `RSVP · ${money(fee * n)} to your dues` : "RSVP yes"}</Button>
              {mine && <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/events/${id}/rsvp`, { unit_id: unitId, response: "no" }), "RSVP updated")}>Can't make it</Button>}
            </div>
          </Card>
        );
      })}
      {q.rows?.length === 0 && <Empty>No upcoming events.</Empty>}
    </div>
  );
}

function Polls({ projectId, unitId }: { projectId: string; unitId: string }) {
  const q = useList("polls", "/polls", { project_id: projectId });
  const act = useAct();
  const [pick, setPick] = useState<Record<string, string>>({});
  return (
    <div className="space-y-3">
      <Feedback error={act.error} notice={act.notice} />
      {(q.rows ?? []).map((p) => {
        const id = String(p.poll_id); const options = (p.options as { id: string; label: string }[]) ?? [];
        const results = p.results as { ballots: number; counts: Record<string, number> } | null;
        return (
          <Card key={id} title={String(p.title)} actions={<StatusBadge status={String(p.status)} />}>
            <p className="mb-2 text-xs text-slate-500">Closes {dateTime(String(p.closes_at))} · one vote per {String(p.voting_basis)}</p>
            {p.has_voted ? <p className="text-sm text-emerald-700">You have voted.</p> : p.status === "open" ? (
              <div className="space-y-1">
                {options.map((o) => (
                  <label key={o.id} className="flex items-center gap-2 text-sm">
                    <input type="radio" name={id} checked={pick[id] === o.id} onChange={() => setPick({ ...pick, [id]: o.id })} /> {o.label}
                  </label>
                ))}
                <Button size="sm" className="mt-2" disabled={!pick[id]}
                  onClick={() => act.run(() => post(`/polls/${id}/vote`, { option_ids: [pick[id]], unit_id: unitId }), "Vote recorded")}>Vote</Button>
              </div>
            ) : null}
            {results && (
              <ul className="mt-2 space-y-1 text-sm">
                {options.map((o) => <li key={o.id}>{o.label}: <strong>{results.counts[o.id] ?? 0}</strong></li>)}
                <li className="text-xs text-slate-500">{results.ballots} ballots</li>
              </ul>
            )}
          </Card>
        );
      })}
      {q.rows?.length === 0 && <Empty>No polls.</Empty>}
    </div>
  );
}

interface Slot { starts_at: string; ends_at: string; available: boolean; remaining: number }

function Amenities({ projectId, unitId }: { projectId: string; unitId: string }) {
  const amenities = useList("amenities", "/amenities", { project_id: projectId });
  const bookings = useList("bookings", "/amenity-bookings", { unit_id: unitId, upcoming: true });
  const [sel, setSel] = useState<Row | null>(null);
  const [day, setDay] = useState(todayISO());
  const avail = useGet<{ slots: Slot[]; blackout: boolean; fee_per_slot: string }>("avail",
    `/amenities/${String(sel?.id)}/availability`, { date: day }, { enabled: !!sel });
  const act = useAct();
  const book = (s: Slot) => act.run(() => post("/amenity-bookings", { amenity_id: sel?.id, unit_id: unitId,
    starts_at: s.starts_at, ends_at: s.ends_at, participants: 1, expected_fee: avail.data?.fee_per_slot ?? null }, true),
  "Booking requested");
  return (
    <div className="space-y-4">
      <Feedback error={act.error} notice={act.notice} />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {(amenities.rows ?? []).map((a) => (
          <button key={String(a.id)} onClick={() => setSel(a)} className="rounded-[24px] bg-card p-5 text-left ring-1 ring-transparent transition hover:bg-white hover:ring-black/10 focus-visible:outline-2 focus-visible:outline-ink">
            <p className="font-medium">{String(a.name)}</p>
            <p className="text-sm text-slate-500">{String(a.open_time).slice(0, 5)}–{String(a.close_time).slice(0, 5)} · {Number(a.fee) ? `${money(String(a.fee))}/slot` : "Free"}</p>
            {a.requires_approval ? <Badge tone="violet">Needs approval</Badge> : null}
          </button>
        ))}
        {amenities.rows?.length === 0 && <Empty>No bookable amenities.</Empty>}
      </div>
      <Card title="Your upcoming bookings">
        <DataTable rows={bookings.rows} empty="No upcoming bookings."
          columns={[{ key: "amenity_name", label: "Amenity" }, { key: "starts_at", label: "Starts" }, { key: "fee", label: "Fee" },
            { key: "status", label: "Status" }, { key: "x", label: "", render: (b) => ["confirmed", "pending"].includes(String(b.status)) ?
              <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/amenity-bookings/${String(b.id)}/cancel`, {}), "Booking cancelled")}>Cancel</Button> : null }]} />
      </Card>
      {sel && (
        <Modal open onClose={() => setSel(null)} title={`Book ${String(sel.name)}`}>
          <Field label="Date"><Input type="date" value={day} min={todayISO()} onChange={(e) => setDay(e.target.value)} /></Field>
          {avail.data?.blackout && <p className="text-sm text-red-600">Closed on this date.</p>}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {(avail.data?.slots ?? []).map((s) => (
              <Button key={s.starts_at} size="sm" variant={s.available ? "secondary" : "ghost"} disabled={!s.available || act.pending}
                onClick={() => book(s)}>{new Date(s.starts_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</Button>
            ))}
          </div>
          {Number(avail.data?.fee_per_slot ?? 0) > 0 && <p className="text-xs text-slate-500">{money(avail.data?.fee_per_slot)} per slot is added to your dues.</p>}
          <Feedback error={act.error} notice={act.notice} />
        </Modal>
      )}
    </div>
  );
}

function Visitors({ unitId }: { unitId: string }) {
  const passes = useList("passes", "/visitor-passes", { unit_id: unitId });
  const [f, setF] = useState({ guest_name: "", guest_phone: "", pass_type: "guest", day: todayISO(), from: "10:00", until: "22:00",
    last: todayISO(2), guest_count: 1 });
  const [several, setSeveral] = useState(false);
  const [created, setCreated] = useState<Row | null>(null);
  const act = useAct();
  const range = { first: f.day, last: f.last, from: f.from, until: f.until };
  const problem = several ? severalDayProblem(range) : null;
  const days = dayCount(f.day, f.last);
  const create = () => act.run(async () => {
    const when = several ? severalDayBody(range)
      : { valid_from: localDateTime(f.day, f.from), valid_until: localDateTime(f.day, f.until) };
    const p = await post<Row>("/visitor-passes", { unit_id: unitId, guest_name: f.guest_name, guest_phone: f.guest_phone || null,
      pass_type: f.pass_type, guest_count: f.guest_count, ...when }, true);
    setCreated(p);
  }, "Pass created");
  return (
    <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
      <Card title="Pre-approve a visitor">
        <div className="space-y-3">
          <Field label="Visitor name"><Input value={f.guest_name} onChange={(e) => setF({ ...f, guest_name: e.target.value })} /></Field>
          <Field label="Phone (optional)"><Input value={f.guest_phone} onChange={(e) => setF({ ...f, guest_phone: e.target.value })} /></Field>
          <Field label="Type"><Select value={f.pass_type} onChange={(e) => setF({ ...f, pass_type: e.target.value })}
            options={["guest", "delivery", "cab", "service"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <div className="flex gap-2" role="group" aria-label="How long">
            <Button size="sm" variant={several ? "secondary" : "primary"} aria-pressed={!several} onClick={() => setSeveral(false)}>One day</Button>
            <Button size="sm" variant={several ? "primary" : "secondary"} aria-pressed={several} onClick={() => {
              setSeveral(true);
              if (f.last < f.day) setF({ ...f, last: f.day });
            }}>Several days</Button>
          </div>
          {several ? (<>
            <div className="grid grid-cols-2 gap-2">
              <Field label="First day"><Input type="date" value={f.day} min={todayISO()} onChange={(e) => setF({ ...f, day: e.target.value })} /></Field>
              <Field label="Last day"><Input type="date" value={f.last} min={f.day} onChange={(e) => setF({ ...f, last: e.target.value })} /></Field>
              <Field label="Each day from"><Input type="time" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></Field>
              <Field label="Each day until"><Input type="time" value={f.until} onChange={(e) => setF({ ...f, until: e.target.value })} /></Field>
            </div>
            <p className="text-xs text-slate-500">{problem ?? `${days} day${days === 1 ? "" : "s"}. The gate lets ${f.guest_name || "your visitor"} in any number of times between ${f.from} and ${f.until} on these days.`}</p>
          </>) : (
            <div className="grid grid-cols-3 gap-2">
              <Field label="Date"><Input type="date" value={f.day} onChange={(e) => setF({ ...f, day: e.target.value })} /></Field>
              <Field label="From"><Input type="time" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></Field>
              <Field label="Until"><Input type="time" value={f.until} onChange={(e) => setF({ ...f, until: e.target.value })} /></Field>
            </div>
          )}
          <Button disabled={!f.guest_name || Boolean(problem)} loading={act.pending} onClick={create}>Create pass</Button>
          <Feedback error={act.error} notice={null} />
        </div>
      </Card>
      <Card title="Active passes">
        <DataTable rows={passes.rows} empty="No active passes."
          columns={[{ key: "guest_name", label: "Visitor" }, { key: "pass_type", label: "Type" },
            { key: "valid_from", label: "When", render: (p) => passWindowLabel(p) },
            { key: "use_count", label: "Entries", render: (p) => entriesLabel(p) }, { key: "status", label: "Status" },
            { key: "x", label: "", render: (p) => p.status === "active" ? <Button size="sm" variant="ghost"
              onClick={() => act.run(() => post(`/visitor-passes/${String(p.id)}/revoke`), "Pass revoked")}>Revoke</Button> : null }]} />
      </Card>
      {created && (
        <Modal open onClose={() => setCreated(null)} title="Share this pass">
          <p className="text-sm">Share the code or QR with <strong>{String(created.guest_name)}</strong>. It is shown only now.</p>
          <div className="flex flex-col items-center gap-3 py-2">
            {created.token ? <Qr value={String(created.token)} /> : null}
            <p className="font-figure text-[52px] leading-none tracking-[0.12em]">{String(created.code ?? "")}</p>
            <p className="text-xs text-slate-500">Valid {passWindowLabel(created)}{isSeveralDay(created) ? ", any number of entries" : ""}</p>
          </div>
        </Modal>
      )}
    </div>
  );
}

function Incidents({ projectId, unitId }: { projectId: string; unitId: string }) {
  const q = useList("incidents", "/incidents", { project_id: projectId });
  const [f, setF] = useState({ incident_type: "noise", description: "", location: "", severity: "medium" });
  const act = useAct();
  return (
    <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
      <Card title="Report an incident">
        <div className="space-y-3">
          <Field label="Type"><Select value={f.incident_type} onChange={(e) => setF({ ...f, incident_type: e.target.value })}
            options={["noise", "parking", "security", "cleanliness", "pet", "other"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <Field label="What happened?"><Textarea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
          <Field label="Where?"><Input value={f.location} onChange={(e) => setF({ ...f, location: e.target.value })} /></Field>
          <Button disabled={f.description.length < 5} loading={act.pending} onClick={() => act.run(async () => {
            await post("/incidents", { ...f, project_id: projectId, unit_id: unitId, location: f.location || null });
            setF({ ...f, description: "", location: "" });
          }, "Reported to the management office")}>Report</Button>
          <Feedback error={act.error} notice={act.notice} />
        </div>
      </Card>
      <Card title="Your reports">
        <DataTable rows={q.rows} empty="Nothing reported."
          columns={[{ key: "number", label: "Number" }, { key: "incident_type", label: "Type" }, { key: "description", label: "Details" },
            { key: "status", label: "Status" }, { key: "created_at", label: "Reported" }]} />
      </Card>
    </div>
  );
}

export default function ResidentCommunity() {
  const { me, unitId } = useAuth();
  const unit = me?.units.find((u) => u.unit_id === unitId);
  const [tab, setTab] = useState<Tab>("notices");
  if (!unit) return <Empty>No unit linked.</Empty>;
  return (
    <div>
      <PageHeader title="Community" subtitle={`${unit.project_name} · updated ${date(todayISO())}`} />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "notices", label: "Notices" }, { value: "events", label: "Events" },
        { value: "polls", label: "Polls" }, { value: "amenities", label: "Amenities" }, { value: "visitors", label: "Visitors" },
        { value: "incidents", label: "Incidents" }]} />
      {tab === "notices" && <Notices projectId={unit.project_id} />}
      {tab === "events" && <Events projectId={unit.project_id} unitId={unit.unit_id} />}
      {tab === "polls" && <Polls projectId={unit.project_id} unitId={unit.unit_id} />}
      {tab === "amenities" && <Amenities projectId={unit.project_id} unitId={unit.unit_id} />}
      {tab === "visitors" && <Visitors unitId={unit.unit_id} />}
      {tab === "incidents" && <Incidents projectId={unit.project_id} unitId={unit.unit_id} />}
    </div>
  );
}
