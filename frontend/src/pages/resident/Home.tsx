import { Link } from "react-router-dom";
import { MessageSquareText, Plus } from "lucide-react";
import { post } from "@/lib/api";
import { useAct } from "@/lib/mutate";
import { Feedback } from "@/components/Feedback";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { dueLabel, money } from "@/lib/format";
import { Empty, StatusBadge } from "@/components/ui";
import { OwnerApprovalsCard } from "@/features/approvals/OwnerApprovals";
import {
  BoardAction, BoardGrid, CardHead, CardLink, Chip, Figure, MESH, Note, SIGNAL, SignalBoard, SignalCard, SignalRings, SignalTile,
  StatusPill,
} from "@/components/ui/signal-matrix-board";

interface Dues { outstanding: number; overdue: number; advance_credit: number; next_due_date: string | null; can_pay: boolean }

const pillButton = "inline-flex items-center justify-center rounded-[8px] px-4 py-2.5 font-label text-[13.5px] font-medium transition-colors disabled:opacity-50";

export default function ResidentHome() {
  const { me, unitId, meta, can } = useAuth();
  const unit = me?.units.find((u) => u.unit_id === unitId);
  const dues = useGet<Dues>("dues", "/billing/dues", { unit_id: unitId }, { enabled: !!unitId });
  const srs = useList("srs", "/service-requests", { unit_id: unitId, page_size: 5 }, { enabled: !!unitId });
  const notices = useList("notices", "/notices", { project_id: unit?.project_id }, { enabled: !!unit });
  const subs = useList("subs", "/services/subscriptions", { unit_id: unitId, status: "active" }, { enabled: !!unitId });
  // An owner who does not live in the flat (for example once it is rented out) has no household access.
  const household = can("view_household");
  const reminders = useList("reminders", "/household-reminders", { unit_id: unitId }, { enabled: !!unitId && household });
  const gate = useList("gate-mine", "/gate/entries", { unit_id: unitId, page_size: 10 }, { enabled: !!unitId, refetchInterval: 20_000 });
  const waiting = (gate.rows ?? []).filter((e) => e.approval_status === "pending");
  const act = useAct();

  if (!unit) return <Empty>No unit is linked to your account yet. Ask the management office to add you.</Empty>;
  const open = (srs.rows ?? []).filter((r) => !["closed", "cancelled", "resolved"].includes(String(r.status)));
  const activeReminders = (reminders.rows ?? []).filter((r) => r.status === "active").length;
  const d = dues.data;
  const overdue = !!d && Number(d.overdue) > 0;
  const ai = can("access_ai_command_center");
  const first = me?.full_name.split(" ")[0] ?? "";
  const place = `${unit.unit_number}${unit.tower_name ? ` · ${unit.tower_name}` : ""} · ${unit.project_name}`;

  return (
    <SignalBoard
      mark={(meta?.company?.name ?? "A").slice(0, 1).toUpperCase()}
      name={place}
      title={`Hello, ${first}.`}
      description="Your home at a glance: what you owe, what you have asked for, what the community is saying and who is at the gate."
      actions={<>
        <BoardAction label="Raise a request" to="/r/requests"><Plus size={17} strokeWidth={1.5} /></BoardAction>
        {ai && <BoardAction label="Ask the assistant" to="/r/ai"><MessageSquareText size={17} strokeWidth={1.5} /></BoardAction>}
      </>}
    >
      <BoardGrid className="mt-7">
        {/* A request that needs this resident's decision, such as a tenant for a flat they own. */}
        <OwnerApprovalsCard />
        {/* Someone is waiting at the gate: this comes first and stays actionable. */}
        {waiting.length > 0 && (
          <SignalCard background={MESH.rose} grain dark delay={0.04} className="md:col-span-12">
            <CardHead kicker="Gate" title="At the gate now" sub="The guard is waiting for your answer."
              right={<StatusPill text={`${waiting.length} waiting`} dot />} />
            <div className="mt-5 divide-y divide-white/20">
              {waiting.map((e) => (
                <div key={String(e.id)} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <p className="font-label text-[15px]"><strong className="font-display font-semibold">{String(e.visitor_name)}</strong>
                    <span style={{ color: "rgba(255,255,255,.8)" }}> · {String(e.entry_type).replace("_", " ")}
                      {e.company_name ? ` · ${String(e.company_name)}` : ""}</span></p>
                  <div className="flex gap-2">
                    <button type="button" className={pillButton} style={{ background: "#fff", color: SIGNAL.ink }} disabled={act.pending}
                      onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/decision`, { approve: true }), "Visitor allowed in")}>Allow</button>
                    <button type="button" className={pillButton} style={{ background: "rgba(23,23,21,.28)", color: "#fff" }} disabled={act.pending}
                      onClick={() => act.run(() => post(`/gate/entries/${String(e.id)}/decision`, { approve: false }), "Visitor denied")}>Deny</button>
                  </div>
                </div>
              ))}
            </div>
            <div className="rounded-[14px] bg-white/90 text-ink empty:hidden"><Feedback error={act.error} notice={act.notice} /></div>
          </SignalCard>
        )}

        <SignalCard background={SIGNAL.canvas} delay={0.08} className="!p-2 md:col-span-12">
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
            <SignalTile label="Open requests" state={open.length ? SIGNAL.amber : SIGNAL.acid} delay={0.14} footnote={<Link to="/r/requests" className="underline-offset-2 hover:underline">view</Link>}>
              <Figure value={srs.rows ? String(open.length) : "…"} size="sm" delay={0.25} />
            </SignalTile>
            <SignalTile label="Subscriptions" state={SIGNAL.stone} delay={0.2} footnote={<Link to="/r/services" className="underline-offset-2 hover:underline">active</Link>}>
              <Figure value={subs.rows ? String(subs.rows.length) : "…"} size="sm" delay={0.3} />
            </SignalTile>
            <SignalTile label="Reminders" state={SIGNAL.stone} delay={0.26} footnote={<Link to="/r/household" className="underline-offset-2 hover:underline">household</Link>}>
              <Figure value={!household ? "—" : reminders.rows ? String(activeReminders) : "…"} size="sm" delay={0.35} />
            </SignalTile>
            <SignalTile label="Notices" state={(notices.rows ?? []).some((n) => n.is_urgent) ? SIGNAL.amber : SIGNAL.stone} delay={0.32}
              footnote={<Link to="/r/community" className="underline-offset-2 hover:underline">community</Link>}>
              <Figure value={notices.rows ? String(notices.rows.length) : "…"} size="sm" delay={0.4} />
            </SignalTile>
          </div>
        </SignalCard>

        {/* Dues, to the paisa: residents need the exact amount, not a rounded one. */}
        <SignalCard background={overdue ? MESH.clay : MESH.cool} grain dark delay={0.14} className="min-h-[280px] md:col-span-7">
          <CardHead kicker="Dues" title="Outstanding" sub={d ? dueLabel(d.next_due_date) : undefined}
            right={<CardLink to="/r/billing" label="Dues" />} />
          <div className="mt-auto pt-8">
            <Figure value={d ? money(d.outstanding) : "…"} size="lg" delay={0.4} className="max-w-full" />
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-1.5">
                {d && overdue && <Chip>Overdue {money(d.overdue)}</Chip>}
                {d && Number(d.advance_credit) > 0 && <Chip>Advance credit {money(d.advance_credit)}</Chip>}
                {d && !overdue && Number(d.outstanding) <= 0 && <Chip>All paid</Chip>}
              </div>
              {d?.can_pay && Number(d.outstanding) > 0 && (
                <Link to="/r/billing" className={pillButton} style={{ background: "#fff", color: SIGNAL.ink }}>Pay now</Link>
              )}
            </div>
          </div>
        </SignalCard>

        <SignalCard delay={0.2} className="md:col-span-5">
          <CardHead kicker="Service" title="Your requests" right={<CardLink to="/r/requests" label="All requests" />} />
          <div className="mt-4 divide-y divide-black/5">
            {(srs.rows ?? []).map((r) => (
              <div key={String(r.id)} className="flex items-center justify-between gap-3 py-2.5">
                <div className="min-w-0">
                  <p className="truncate font-label text-[14px] font-medium">{String(r.title)}</p>
                  <p className="font-label text-[12px]" style={{ color: SIGNAL.muted }}>{String(r.number)} · {String(r.category_name ?? "")}</p>
                </div>
                <StatusBadge status={String(r.status)} />
              </div>
            ))}
            {srs.rows?.length === 0 && <Note className="py-3">No requests yet.</Note>}
          </div>
        </SignalCard>

        <SignalCard delay={0.26} className={ai ? "md:col-span-7" : "md:col-span-12"}>
          <CardHead kicker="Community" title="Notices" right={<CardLink to="/r/community" label="Community" />} />
          <div className="mt-4 divide-y divide-black/5">
            {(notices.rows ?? []).slice(0, 4).map((n: Row) => (
              <div key={String(n.id)} className="py-2.5">
                <p className="font-label text-[14px] font-medium">{String(n.title)}
                  {n.is_urgent ? <span className="ml-2 align-middle"><StatusPill text="Urgent" dot tone={SIGNAL.amber} /></span> : null}</p>
                <p className="mt-0.5 line-clamp-2 font-label text-[13px]" style={{ color: SIGNAL.soft }}>{String(n.body)}</p>
              </div>
            ))}
            {notices.rows?.length === 0 && <Note className="py-3">No notices.</Note>}
          </div>
        </SignalCard>

        {ai && (
          <SignalCard background={MESH.sand} grain dark delay={0.32} className="min-h-[220px] md:col-span-5">
            <div className="flex items-start justify-between gap-3">
              <div className="font-display text-[19px] font-semibold leading-[1.2] tracking-[-0.02em]">Ask about<br />your home</div>
              <CardLink to="/r/ai" label="AI assistant" />
            </div>
            <SignalRings />
            <Note>Dues, requests, bookings or a delivery: ask in plain words. Anything that costs money waits for your confirmation.</Note>
          </SignalCard>
        )}
      </BoardGrid>
    </SignalBoard>
  );
}
