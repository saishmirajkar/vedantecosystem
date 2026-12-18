import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Empty, Field, Input, PageHeader, Select, StatusBadge } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { entriesLabel, gatePassLine, isSeveralDay, passWindowLabel } from "@/features/visitors/passWindow";

interface Verify { valid: boolean; reason?: string; pass?: Row; day_of?: number; days?: number }

export default function Gate() {
  const { me, projectId } = useAuth();
  const pid = projectId ?? me?.projects[0]?.id;
  const expected = useList("gate-expected", "/gate/expected", { project_id: pid }, { enabled: !!pid, refetchInterval: 30_000 });
  const inside = useList("gate-active", "/gate/active", { project_id: pid }, { enabled: !!pid, refetchInterval: 30_000 });
  const [code, setCode] = useState("");
  const [result, setResult] = useState<Verify | null>(null);
  const [walk, setWalk] = useState({ visitor_name: "", visitor_phone: "", unit_number: "", unit_id: "", entry_type: "walk_in", purpose: "" });
  const units = useList<{ id: string; unit_number: string }>("units", "/units", { project_id: pid, q: walk.unit_number, page_size: 8 },
    { enabled: walk.unit_number.length >= 2 && !walk.unit_id });
  const act = useAct();
  if (!pid) return <Empty>No project assigned.</Empty>;
  return (
    <div className="space-y-4">
      <PageHeader title="Gate console" subtitle="Verify passes, log walk-ins and track who is inside." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Verify a pass or staff code">
          <div className="flex gap-2">
            <Input aria-label="Code" placeholder="6-digit code or scanned token" value={code} onChange={(e) => { setCode(e.target.value); setResult(null); }} />
            <Button variant="secondary" disabled={!code} onClick={() => act.run(async () => {
              setResult(await post<Verify>("/gate/verify", { project_id: pid, ...(code.length > 12 ? { token: code } : { code }) }));
            })}>Verify</Button>
          </div>
          {result && (result.valid ? (
            <div className="mt-3 rounded-[18px] bg-emerald-50 p-4 text-sm">
              <p className="font-semibold text-emerald-800">Valid · {String(result.pass?.guest_name)} → Unit {String(result.pass?.unit_number)}</p>
              <p>{humanize(String(result.pass?.pass_type))} · {String(result.pass?.guest_count)} guest(s)</p>
              {result.pass && gatePassLine(result.pass, result.day_of, result.days) &&
                <p className="mt-1 font-medium text-emerald-900" data-several-day>{gatePassLine(result.pass, result.day_of, result.days)}</p>}
              <Button size="sm" className="mt-2" onClick={() => act.run(async () => {
                await post("/gate/entries", { project_id: pid, ...(code.length > 12 ? { token: code } : { code }) }); setCode(""); setResult(null);
              }, "Entry logged")}>Allow entry</Button>
            </div>
          ) : <p className="mt-3 rounded-[18px] bg-red-50 p-4 text-sm text-red-700">Not valid: {result.reason}</p>)}
        </Card>
        <Card title="Walk-in / delivery">
          <div className="space-y-2">
            <div className="grid grid-cols-2 gap-2">
              <Field label="Visitor name"><Input value={walk.visitor_name} onChange={(e) => setWalk({ ...walk, visitor_name: e.target.value })} /></Field>
              <Field label="Phone"><Input value={walk.visitor_phone} onChange={(e) => setWalk({ ...walk, visitor_phone: e.target.value })} /></Field>
              <Field label="Unit"><Input value={walk.unit_number} onChange={(e) => setWalk({ ...walk, unit_number: e.target.value, unit_id: "" })} /></Field>
              <Field label="Type"><Select value={walk.entry_type} onChange={(e) => setWalk({ ...walk, entry_type: e.target.value })}
                options={["walk_in", "delivery", "service", "cab"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
            </div>
            {!walk.unit_id && (units.rows ?? []).length > 0 && <div className="flex flex-wrap gap-1">{(units.rows ?? []).map((u) => (
              <Button key={u.id} size="sm" variant="secondary" onClick={() => setWalk({ ...walk, unit_id: u.id, unit_number: u.unit_number })}>{u.unit_number}</Button>))}</div>}
            <Button disabled={!walk.visitor_name || !walk.unit_id} loading={act.pending} onClick={() => act.run(async () => {
              await post("/gate/entries", { project_id: pid, unit_id: walk.unit_id, entry_type: walk.entry_type, visitor_name: walk.visitor_name,
                visitor_phone: walk.visitor_phone || null, purpose: walk.purpose || null });
              setWalk({ visitor_name: "", visitor_phone: "", unit_number: "", unit_id: "", entry_type: "walk_in", purpose: "" });
            }, "Resident asked to approve")}>Ask resident to approve</Button>
          </div>
        </Card>
      </div>
      <Feedback error={act.error} notice={act.notice} />
      <Card title="Inside now">
        <DataTable rows={inside.rows} empty="Nobody logged inside."
          columns={[{ key: "visitor_name", label: "Visitor" }, { key: "unit_number", label: "Unit" }, { key: "entry_type", label: "Type" },
            { key: "approval_status", label: "Approval", render: (e) => <StatusBadge status={String(e.approval_status)} /> },
            { key: "entered_at", label: "Entered" }, { key: "overstay", label: "", render: (e) => e.overstay ? <Badge tone="red">Overstay</Badge> : null },
            { key: "x", label: "", render: (e) => <div className="flex gap-1">
              {e.approval_status === "pending" && <>
                <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/phone-decision`, { approve: true, note: "Approved by phone" }), "Approved")}>Approved by phone</Button>
                <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/phone-decision`, { approve: false, note: "Denied by phone" }), "Denied")}>Denied</Button>
              </>}
              {Boolean(e.entered_at) && !e.exited_at && <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/exit`), "Exit logged")}>Exit</Button>}
            </div> }]} />
      </Card>
      <Card title="Expected today">
        <DataTable rows={expected.rows} empty="No passes expected."
          columns={[{ key: "guest_name", label: "Visitor" }, { key: "unit_number", label: "Unit" }, { key: "pass_type", label: "Type" },
            { key: "valid_from", label: "When", render: (p) => passWindowLabel(p) },
            { key: "use_count", label: "Entries", render: (p) => isSeveralDay(p) ? entriesLabel(p) : "" }]} />
      </Card>
    </div>
  );
}
