import { Link } from "react-router-dom";
import { post } from "@/lib/api";
import { useAct } from "@/lib/mutate";
import { Feedback } from "@/components/Feedback";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { date, money } from "@/lib/format";
import { Button, Card, PageHeader, Stat, StatusBadge, Empty } from "@/components/ui";

interface Dues { outstanding: number; overdue: number; advance_credit: number; next_due_date: string | null; can_pay: boolean }

export default function ResidentHome() {
  const { me, unitId } = useAuth();
  const unit = me?.units.find((u) => u.unit_id === unitId);
  const dues = useGet<Dues>("dues", "/billing/dues", { unit_id: unitId }, { enabled: !!unitId });
  const srs = useList("srs", "/service-requests", { unit_id: unitId, page_size: 5 }, { enabled: !!unitId });
  const notices = useList("notices", "/notices", { project_id: unit?.project_id }, { enabled: !!unit });
  const subs = useList("subs", "/services/subscriptions", { unit_id: unitId, status: "active" }, { enabled: !!unitId });
  const reminders = useList("reminders", "/household-reminders", { unit_id: unitId }, { enabled: !!unitId });
  const gate = useList("gate-mine", "/gate/entries", { unit_id: unitId, page_size: 10 }, { enabled: !!unitId, refetchInterval: 20_000 });
  const waiting = (gate.rows ?? []).filter((e) => e.approval_status === "pending");
  const act = useAct();

  if (!unit) return <Empty>No unit is linked to your account yet. Ask the management office to add you.</Empty>;
  const open = (srs.rows ?? []).filter((r) => !["closed", "cancelled", "resolved"].includes(String(r.status)));
  return (
    <div className="space-y-5">
      <PageHeader title={`Hello, ${me?.full_name.split(" ")[0] ?? ""}`}
        subtitle={`${unit.unit_number}${unit.tower_name ? ` · ${unit.tower_name}` : ""} · ${unit.project_name}`} />
      {waiting.length > 0 && (
        <Card title="At the gate now">
          {waiting.map((e) => (
            <div key={String(e.id)} className="flex flex-wrap items-center justify-between gap-2 py-1">
              <p className="text-sm"><strong>{String(e.visitor_name)}</strong> · {String(e.entry_type).replace("_", " ")}
                {e.company_name ? ` · ${String(e.company_name)}` : ""}</p>
              <div className="flex gap-2">
                <Button size="sm" onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/decision`, { approve: true }), "Visitor allowed in")}>Allow</Button>
                <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/decision`, { approve: false }), "Visitor denied")}>Deny</Button>
              </div>
            </div>
          ))}
          <Feedback error={act.error} notice={act.notice} />
        </Card>
      )}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Outstanding" value={dues.data ? money(dues.data.outstanding) : "…"}
          tone={dues.data && dues.data.overdue > 0 ? "red" : undefined}
          hint={dues.data?.next_due_date ? `Next due ${date(dues.data.next_due_date)}` : undefined} />
        <Stat label="Open requests" value={srs.rows ? open.length : "…"} />
        <Stat label="Active subscriptions" value={subs.rows?.length ?? "…"} />
        <Stat label="Reminders" value={(reminders.rows ?? []).filter((r) => r.status === "active").length} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Notices" actions={<Link to="/r/community" className="text-sm text-brand">All</Link>}>
          {(notices.rows ?? []).slice(0, 4).map((n: Row) => (
            <div key={String(n.id)} className="border-b border-slate-100 py-2 last:border-0">
              <p className="text-sm font-medium">{String(n.title)} {n.is_urgent ? <span className="text-red-600">· Urgent</span> : null}</p>
              <p className="line-clamp-2 text-sm text-slate-600">{String(n.body)}</p>
            </div>
          ))}
          {notices.rows?.length === 0 && <Empty>No notices.</Empty>}
        </Card>
        <Card title="Your requests" actions={<Link to="/r/requests" className="text-sm text-brand">All</Link>}>
          {(srs.rows ?? []).map((r) => (
            <div key={String(r.id)} className="flex items-center justify-between border-b border-slate-100 py-2 last:border-0">
              <div><p className="text-sm font-medium">{String(r.title)}</p>
                <p className="text-xs text-slate-500">{String(r.number)} · {String(r.category_name ?? "")}</p></div>
              <StatusBadge status={String(r.status)} />
            </div>
          ))}
          {srs.rows?.length === 0 && <Empty>No requests yet.</Empty>}
        </Card>
      </div>
    </div>
  );
}
