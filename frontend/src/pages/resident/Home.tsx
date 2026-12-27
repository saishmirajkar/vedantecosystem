import { Link } from "react-router-dom";
import { MessageSquareText, Plus } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { useGet, useList } from "@/lib/data";
import { date, dueLabel, money } from "@/lib/format";
import { Empty, StatusBadge } from "@/components/ui";
import {
  BoardAction, BoardGrid, CardHead, CardLink, Chip, Figure, MESH, Note, SIGNAL, SignalBoard, SignalCard, SignalRings, SignalTile,
} from "@/components/ui/signal-matrix-board";

interface Dues { outstanding: number; overdue: number; advance_credit: number; next_due_date: string | null; can_pay: boolean }
interface Dev { statement: { version: number; management_fee: string; fee_frequency: string; delegated_authority_limit: string;
  emergency_response_hours: number; routine_response_days: number } | null;
  cost_groups: { id: string; name: string; my_share?: string | null }[];
  insurance: { insurer: string; excess: string; end_date: string; current: boolean }[] }

const pillButton = "inline-flex items-center justify-center rounded-[8px] px-4 py-2.5 font-label text-[13.5px] font-medium transition-colors disabled:opacity-50";

export default function ResidentHome() {
  const { me, unitId, meta, can } = useAuth();
  const unit = me?.units.find((u) => u.unit_id === unitId);
  const dues = useGet<Dues>("dues", "/billing/dues", { unit_id: unitId }, { enabled: !!unitId });
  const srs = useList("srs", "/service-requests", { unit_id: unitId, page_size: 5 }, { enabled: !!unitId });
  const dev = useGet<Dev>("development", `/projects/${unit?.project_id}/development`, undefined, { enabled: !!unit });
  const complaints = useList("complaints", "/complaints", {}, { enabled: !!unitId });

  if (!unit) return <Empty>No unit is linked to your account yet. Ask the management office to add you.</Empty>;
  const open = (srs.rows ?? []).filter((r) => !["closed", "cancelled", "resolved"].includes(String(r.status)));
  const openComplaints = (complaints.rows ?? []).filter((c) => c.status !== "closed").length;
  const st = dev.data?.statement;
  const shares = (dev.data?.cost_groups ?? []).filter((g) => g.my_share);
  const pol = dev.data?.insurance.find((p) => p.current);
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
      description="Your factoring account at a glance: what you owe, the repairs you have reported, and what we look after for your development."
      actions={<>
        <BoardAction label="Report a repair" to="/r/requests"><Plus size={17} strokeWidth={1.5} /></BoardAction>
        {ai && <BoardAction label="Ask the assistant" to="/r/ai"><MessageSquareText size={17} strokeWidth={1.5} /></BoardAction>}
      </>}
    >
      <BoardGrid className="mt-7">
        <SignalCard background={SIGNAL.canvas} delay={0.08} className="!p-2 md:col-span-12">
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
            <SignalTile label="Open repairs" state={open.length ? SIGNAL.amber : SIGNAL.acid} delay={0.14} footnote={<Link to="/r/requests" className="underline-offset-2 hover:underline">view</Link>}>
              <Figure value={srs.rows ? String(open.length) : "…"} size="sm" delay={0.25} />
            </SignalTile>
            <SignalTile label="Complaints" state={openComplaints ? SIGNAL.amber : SIGNAL.stone} delay={0.2} footnote={<Link to="/r/complaints" className="underline-offset-2 hover:underline">open</Link>}>
              <Figure value={complaints.rows ? String(openComplaints) : "…"} size="sm" delay={0.3} />
            </SignalTile>
            <SignalTile label="Your share" state={SIGNAL.stone} delay={0.26} footnote={<Link to="/r/development" className="underline-offset-2 hover:underline">{shares[0]?.name ?? "development"}</Link>}>
              <Figure value={shares[0]?.my_share ? `${(Number(shares[0].my_share) * 100).toFixed(1)}%` : "—"} size="sm" delay={0.35} />
            </SignalTile>
            <SignalTile label="Insurance" state={pol ? SIGNAL.acid : SIGNAL.amber} delay={0.32}
              footnote={<Link to="/r/insurance" className="underline-offset-2 hover:underline">{pol ? `to ${date(pol.end_date)}` : "not recorded"}</Link>}>
              <Figure value={pol ? money(pol.excess) : "—"} size="sm" delay={0.4} />
            </SignalTile>
          </div>
        </SignalCard>

        {/* Exact to the penny: homeowners need the exact amount, not a rounded one. */}
        <SignalCard background={overdue ? MESH.clay : MESH.cool} grain dark delay={0.14} className="min-h-[280px] md:col-span-7">
          <CardHead kicker="Account" title="Outstanding" sub={d ? dueLabel(d.next_due_date) : undefined}
            right={<CardLink to="/r/billing" label="Account" />} />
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
          <CardHead kicker="Repairs" title="Your repair reports" right={<CardLink to="/r/requests" label="All repairs" />} />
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
            {srs.rows?.length === 0 && <Note className="py-3">No repairs reported.</Note>}
          </div>
        </SignalCard>

        <SignalCard delay={0.26} className={ai ? "md:col-span-7" : "md:col-span-12"}>
          <CardHead kicker="Development" title="What we do for you" right={<CardLink to="/r/development" label="Development" />} />
          {st ? <div className="mt-4 space-y-2 font-label text-[14px]" style={{ color: SIGNAL.soft }}>
            <p>Factoring fee <strong className="text-ink">{money(st.management_fee)}</strong> {st.fee_frequency}. We may spend up to
              {" "}<strong className="text-ink">{money(st.delegated_authority_limit)}</strong> on a common repair without asking owners first.</p>
            <p>Emergencies are attended within {st.emergency_response_hours} hours; routine repairs within {st.routine_response_days} working days.</p>
            <p>See who is responsible for what under your title deeds on the Development page.</p>
          </div> : <Note className="py-3">The Written Statement of Services has not been published yet.</Note>}
        </SignalCard>

        {ai && (
          <SignalCard background={MESH.sand} grain dark delay={0.32} className="min-h-[220px] md:col-span-5">
            <div className="flex items-start justify-between gap-3">
              <div className="font-display text-[19px] font-semibold leading-[1.2] tracking-[-0.02em]">Ask about<br />your development</div>
              <CardLink to="/r/ai" label="AI assistant" />
            </div>
            <SignalRings />
            <Note>Your account, a repair, who pays for what under your title deeds, or the insurance: ask in plain words. Nothing is sent until you confirm.</Note>
          </SignalCard>
        )}
      </BoardGrid>
    </SignalBoard>
  );
}
