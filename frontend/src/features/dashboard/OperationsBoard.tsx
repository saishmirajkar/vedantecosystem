/** Owner and manager dashboard as a signal board. Every figure comes from /reports and /approvals. */
import { useState } from "react";
import { MessageSquareText, RefreshCw } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { useGet, useList } from "@/lib/data";
import { dateTime, humanize, money, moneyCompact, pctNumber } from "@/lib/format";
import { ErrorNote, Spinner } from "@/components/ui";
import {
  BoardAction, BoardGrid, BoardTabs, CardHead, CardLink, Chip, Columns, Figure, Legend, MESH, Meter, Note, Orbits,
  RangeRow, Scale, SIGNAL, SignalBoard, SignalCard, SignalRings, SignalTile, Sparkline, StatusPill,
} from "@/components/ui/signal-matrix-board";

interface Collections { billed: number; collected: number; collection_rate: number | null; outstanding: number; overdue: number; units_overdue: number }
interface ProjectKpis {
  project_id: string; project_name: string; units: number; occupied_units: number; open_requests: number;
  sla_breached_open: number; resolved_30d: number; avg_resolution_hours: number | null; sla_compliance_pct: number | null;
  csat: number | null; open_work_orders: number; open_incidents: number; amenity_bookings_30d: number;
  service_orders_30d: number; concierge_requests_30d: number; collections_30d: Collections | null;
}
export interface Portfolio {
  generated_at: string;
  label: string;
  projects: ProjectKpis[];
  totals: Record<string, number>;
  collections_trend: { month: string; billed: number; collected: number }[];
}
interface Ops {
  requests_by_status: Record<string, number>;
  requests_by_category: { category: string; count: number }[];
  requests_per_day: { date: string; raised: number }[];
  work_orders_by_status: Record<string, number>;
}

const VIEWS = [
  { id: "overview", label: "Overview" },
  { id: "collections", label: "Collections" },
  { id: "operations", label: "Operations" },
] as const;
type View = (typeof VIEWS)[number]["id"];

const num = (v: unknown) => (v === null || v === undefined || v === "" ? 0 : Number(v));
const sum = <T,>(rows: T[], f: (r: T) => number) => rows.reduce((a, r) => a + f(r), 0);
const monthLabel = (ym: string) => new Date(`${ym}-01T00:00:00`).toLocaleString(undefined, { month: "short" });
const dayLabel = (d: string) => String(Number(d.slice(8, 10)));

/** Weighted average of a per-project value, weighted by `w`; null when nothing is known. */
function weighted(rows: ProjectKpis[], v: (r: ProjectKpis) => number | null, w: (r: ProjectKpis) => number): number | null {
  const known = rows.filter((r) => v(r) !== null && w(r) > 0);
  const weight = sum(known, w);
  return weight ? sum(known, (r) => (v(r) ?? 0) * w(r)) / weight : null;
}

/** The last `days` calendar days with zeros where nothing was raised. */
function fillDays(rows: { date: string; raised: number }[], days: number) {
  const byDay = new Map(rows.map((r) => [r.date, r.raised]));
  const out: { date: string; raised: number }[] = [];
  const end = rows.length ? new Date(`${rows[rows.length - 1]!.date}T00:00:00`) : new Date();
  const today = new Date();
  const last = end > today ? end : today;
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(last.getFullYear(), last.getMonth(), last.getDate() - i);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    out.push({ date: key, raised: byDay.get(key) ?? 0 });
  }
  return out;
}

export function OperationsBoard({ base }: { base: "/o" | "/m" }) {
  const { projectId, can, meta } = useAuth();
  const [view, setView] = useState<View>("overview");
  const reports = can("view_reports") || can("view_portfolio_analytics");
  const ai = can("access_ai_command_center");
  const port = useGet<Portfolio>("portfolio", "/reports/portfolio", { project_id: projectId }, { enabled: reports });
  const ops = useGet<Ops>("ops", "/reports/operations", { project_id: projectId, days: 30 }, { enabled: reports });
  const approvals = useList("approvals", "/approvals", { status: "pending", project_id: projectId }, { enabled: can("view_approvals") });
  const focus = projectId ?? port.data?.projects[0]?.project_id ?? null;
  const decisions = useGet<{ total: number; automatic: number; waiting: number; blocked: number }>("ai-summary", "/ai-decisions/summary",
    { project_id: focus }, { enabled: !!focus && can("view_ai_decisions") });

  if (!reports) return null;
  if (port.isLoading) return <Spinner />;
  if (port.error) return <ErrorNote error={port.error} />;
  const p = port.data!;
  const rows = p.projects;
  const t = p.totals;
  const company = meta?.company?.name ?? "Residences";
  const name = rows.length === 1 ? rows[0]!.project_name : `${rows.length} projects`;

  const units = num(t.units);
  const occupied = num(t.occupied_units);
  const occ = units ? (100 * occupied) / units : null;
  const coll = {
    billed: sum(rows, (r) => num(r.collections_30d?.billed)),
    collected: sum(rows, (r) => num(r.collections_30d?.collected)),
    outstanding: sum(rows, (r) => num(r.collections_30d?.outstanding)),
    overdue: sum(rows, (r) => num(r.collections_30d?.overdue)),
    unitsOverdue: sum(rows, (r) => num(r.collections_30d?.units_overdue)),
  };
  const hasCollections = rows.some((r) => r.collections_30d);
  const rate = coll.billed ? (100 * coll.collected) / coll.billed : null;
  const resolved = sum(rows, (r) => num(r.resolved_30d));
  const avgHours = weighted(rows, (r) => r.avg_resolution_hours, (r) => num(r.resolved_30d));
  const slaMet = weighted(rows, (r) => r.sla_compliance_pct, (r) => num(r.resolved_30d));
  const dec = decisions.data;
  const trend = p.collections_trend.map((m) => ({ ...m, billed: num(m.billed), collected: num(m.collected) }));
  const monthlyRate = trend.map((m) => (m.billed ? (100 * m.collected) / m.billed : 0));
  const breached = num(t.sla_breached_open);
  const pending = approvals.rows?.length ?? 0;

  // Only the manager shell has full pages behind these cards; the owner reads them here.
  const links = base === "/m"
    ? { requests: can("view_tickets") ? "/m/requests" : undefined, collections: can("view_collections") ? "/m/billing" : undefined,
        workOrders: can("view_tickets") ? "/m/work-orders" : undefined }
    : { requests: undefined, collections: undefined, workOrders: undefined };
  const refresh = () => { void port.refetch(); void ops.refetch(); void approvals.refetch(); };

  return (
    <SignalBoard
      mark={company.slice(0, 1).toUpperCase()}
      name={name}
      title="Your developments, read as signals."
      description={<>Repairs, collections and the AI agents' decisions, gathered into one surface. Every number here is
        calculated from live records, not estimated. Updated {dateTime(p.generated_at)}.</>}
      actions={<>
        <BoardAction label="Refresh" onClick={refresh}><RefreshCw size={17} strokeWidth={1.5} /></BoardAction>
        {ai && <BoardAction label="Ask the AI Command Center" to={`${base}/ai`}><MessageSquareText size={17} strokeWidth={1.5} /></BoardAction>}
      </>}
    >
      <BoardTabs views={VIEWS} value={view} onChange={setView} />

      {view === "overview" && (
        <BoardGrid viewKey="overview">
          {/* Strip: where we are on the left, four totals on the right. */}
          <SignalCard background={SIGNAL.canvas} delay={0.06} className="!p-2 md:col-span-12">
            <div className="grid grid-cols-2 gap-2 lg:grid-cols-5">
              <div className="col-span-2 flex flex-col justify-between gap-6 rounded-[24px] p-4 md:rounded-[29px] lg:col-span-1" style={{ background: SIGNAL.cell }}>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="font-label text-[12px]" style={{ color: SIGNAL.muted }}>{rows.length === 1 ? "Project" : "Portfolio"}</div>
                    <div className="mt-1 break-words font-display text-[22px] font-medium leading-[1.1] tracking-[-0.04em]">{name}</div>
                  </div>
                  {links.requests && <CardLink to={links.requests} label="Requests" />}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <Chip>{units} units</Chip>
                  <Chip>{resolved} resolved in 30 days</Chip>
                </div>
              </div>
              <SignalTile label="Open repairs" state={SIGNAL.stone} delay={0.18} footnote="all flats">
                <Figure value={String(num(t.open_requests))} size="sm" delay={0.3} />
              </SignalTile>
              <SignalTile label="SLA breached" state={breached > 0 ? SIGNAL.amber : SIGNAL.acid} delay={0.24}
                footnote={breached > 0 ? "needs action" : "all on time"}>
                <Figure value={String(breached)} size="sm" delay={0.35} />
              </SignalTile>
              <SignalTile label="Open jobs" state={SIGNAL.stone} delay={0.3} footnote="with contractors">
                <Figure value={String(num(t.open_work_orders))} size="sm" delay={0.4} />
              </SignalTile>
              <SignalTile label="Open incidents" state={num(t.open_incidents) > 0 ? SIGNAL.amber : SIGNAL.acid} delay={0.36}
                footnote="community">
                <Figure value={String(num(t.open_incidents))} size="sm" delay={0.45} />
              </SignalTile>
            </div>
          </SignalCard>

          {/* Occupancy on a scale: the bright tick is today. */}
          <SignalCard background={MESH.cool} grain dark delay={0.12} className="min-h-[280px] md:col-span-6 lg:col-span-5">
            <CardHead kicker="Homes" title="Occupancy" sub="Flats lived in by their owners or let to tenants."
              right={<StatusPill text={`${units - occupied} vacant`} />} />
            <div className="mt-5"><Figure value={pctNumber(occ)} unit="%" size="xl" delay={0.4} /></div>
            <Note className="mt-2.5">{occupied} of {units} units occupied</Note>
            <Scale at={(occ ?? 0) / 100} labels={["empty", "half", "full"]} />
          </SignalCard>

          {/* Collection rate with six months behind it. */}
          <SignalCard background={MESH.sand} grain dark delay={0.18} className="min-h-[280px] md:col-span-6 lg:col-span-4">
            <CardHead kicker="Collections" title="Collected, last 30 days" sub="Share of the bills raised in the last 30 days that is already paid."
              right={links.collections ? <CardLink to={links.collections} label="Collections" /> : undefined} />
            {hasCollections ? (
              <>
                <div className="mt-5 flex flex-wrap items-end justify-between gap-x-4 gap-y-1">
                  <Figure value={pctNumber(rate)} unit="%" size="lg" delay={0.46} />
                  <span className="pb-1 font-display text-[18px] tracking-[-0.02em]">{moneyCompact(coll.collected)}</span>
                </div>
                <Sparkline series={[{ values: monthlyRate }]} domain={[0, 100]} height={84}
                  labels={trend.map((m) => monthLabel(m.month))}
                  summary={`Collection rate by month: ${trend.map((m, i) => `${monthLabel(m.month)} ${pctNumber(monthlyRate[i])}%`).join(", ")}`} />
              </>
            ) : <Note className="mt-5">You can't see collections for this scope.</Note>}
          </SignalCard>

          {/* Two narrow tiles: approvals and the assistant. */}
          <div className="grid gap-3.5 md:col-span-12 md:grid-cols-2 lg:col-span-3 lg:grid-cols-1">
            <SignalCard delay={0.24} className="min-h-[130px] !p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="font-display text-[17px] font-medium leading-[1.2]">Waiting for<br />your approval</div>
                {can("view_approvals") && <CardLink to={`${base}/approvals`} label="Approvals" />}
              </div>
              <div className="mt-auto flex items-end justify-between gap-3 pt-3">
                <Figure value={can("view_approvals") ? String(pending) : "—"} size="sm" delay={0.5} />
                <span className="font-label text-[11.5px]" style={{ color: SIGNAL.muted }}>{pending === 1 ? "request" : "requests"}</span>
              </div>
            </SignalCard>
            {ai && <SignalCard background={MESH.rose} grain dark delay={0.3} className="min-h-[130px] !p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="font-display text-[17px] font-medium leading-[1.2]">Ask the<br />Command Center</div>
                <CardLink to={`${base}/ai`} label="AI Command Center" />
              </div>
              <SignalRings />
              <Note className="!text-[11.5px]">Six departments read your records and draft actions for you to confirm.</Note>
            </SignalCard>}
          </div>

          {/* Service speed. */}
          <SignalCard background={MESH.clay} grain dark delay={0.34} className="min-h-[260px] md:col-span-5">
            <CardHead kicker="Service" title="Time to resolve" sub="Average from raised to resolved, last 30 days."
              right={slaMet !== null ? <StatusPill text={`${pctNumber(slaMet, 0)}% on time`} dot /> : undefined} />
            <div className="mt-5"><Figure value={avgHours === null ? "—" : pctNumber(avgHours)} unit="hours" size="lg" delay={0.52} /></div>
            <Note className="mt-2">{resolved} requests resolved{rows.some((r) => r.csat !== null)
              ? ` · rated ${pctNumber(weighted(rows, (r) => r.csat, (r) => num(r.resolved_30d)))} of 5` : ""}</Note>
            <Meter at={(slaMet ?? 0) / 100} labels={["0%", "resolved within SLA", "100%"]} />
          </SignalCard>

          {/* What the agents decided on their own and what waits for a person. */}
          <SignalCard background={MESH.gold} grain dark delay={0.4} className="min-h-[260px] md:col-span-7">
            <CardHead kicker="AI agents" title="Decisions, last 30 days" right={can("view_ai_decisions") ? <CardLink to={`${base}/ai-decisions`} label="Decision log" /> : undefined} />
            <div className="mt-5 flex flex-1 flex-col items-start gap-6 lg:flex-row lg:items-center">
              <div className="lg:w-[46%]">
                <Figure value={dec ? String(dec.total) : "—"} size="lg" delay={0.58} />
                <ul className="mt-4 space-y-1.5 font-label text-[13px]" style={{ color: "rgba(255,255,255,.82)" }}>
                  <li className="flex justify-between gap-6"><span>Taken within your limits</span><span>{dec?.automatic ?? "—"}</span></li>
                  <li className="flex justify-between gap-6"><span>Waiting for a person</span><span>{dec?.waiting ?? "—"}</span></li>
                  <li className="flex justify-between gap-6"><span>Blocked by compliance</span><span>{dec?.blocked ?? "—"}</span></li>
                </ul>
              </div>
              <div className="relative hidden h-[150px] w-full lg:block lg:flex-1"><Orbits /></div>
            </div>
          </SignalCard>
        </BoardGrid>
      )}

      {view === "collections" && (
        <BoardGrid viewKey="collections">
          <SignalCard background={MESH.mist} grain dark delay={0.06} className="min-h-[300px] md:col-span-7">
            <CardHead kicker="Dues" title="Outstanding today" sub="Everything billed and not yet paid, across all units."
              right={<StatusPill text={`${coll.unitsOverdue} units overdue`} dot tone={coll.unitsOverdue ? SIGNAL.amber : SIGNAL.acid} />} />
            <div className="mt-auto flex flex-wrap items-end justify-between gap-6 pt-8">
              <Figure value={moneyCompact(coll.outstanding)} size="xl" delay={0.34} />
              <div className="flex flex-wrap gap-1.5">
                <Chip>Overdue {moneyCompact(coll.overdue)}</Chip>
                <Chip>Exact {money(coll.outstanding)}</Chip>
              </div>
            </div>
          </SignalCard>

          <SignalCard background={MESH.cool} grain dark delay={0.12} className="min-h-[300px] md:col-span-5">
            <CardHead kicker="Payments" title="Collected each month" sub="Money received, including payments of older dues."
              right={links.collections ? <CardLink to={links.collections} label="Collections" /> : undefined} />
            <div className="mt-5"><Figure value={moneyCompact(trend[trend.length - 1]?.collected ?? 0)} size="lg" delay={0.4} /></div>
            <Note className="mt-1">so far this month</Note>
            <Sparkline series={[{ values: trend.map((m) => m.collected) }, { values: trend.map((m) => m.billed), opacity: 0.4 }]}
              labels={trend.map((m) => monthLabel(m.month))} height={80}
              summary={trend.map((m) => `${monthLabel(m.month)}: collected ${money(m.collected)} of ${money(m.billed)} billed`).join("; ")} />
          </SignalCard>

          <SignalCard delay={0.18} className="min-h-[300px] md:col-span-7">
            <CardHead kicker="Six months" title="Billed and collected" sub="Each column is one month's bills; the dark part is what has been paid." />
            <Columns summary={trend.map((m) => `${monthLabel(m.month)}: ${money(m.collected)} collected of ${money(m.billed)}`).join("; ")}
              items={trend.map((m) => ({
                label: monthLabel(m.month), title: `${money(m.collected)} of ${money(m.billed)}`,
                parts: [
                  { key: "collected", value: m.collected, color: SIGNAL.ink },
                  { key: "open", value: Math.max(0, m.billed - m.collected), color: SIGNAL.light },
                ],
              }))} />
            <Legend items={[{ label: "Collected", color: SIGNAL.ink }, { label: "Not yet collected", color: SIGNAL.light }]} />
          </SignalCard>

          <SignalCard delay={0.24} className="min-h-[300px] md:col-span-5">
            <CardHead kicker="By project" title="Where each project sits" sub="Each reading on a scale from 0 to 100 percent." />
            <div className="mt-7 grid gap-y-7">
              {rows.flatMap((r, i) => {
                const label = rows.length > 1 ? `${r.project_name} · ` : "";
                const o = r.units ? (100 * r.occupied_units) / r.units : 0;
                const c = r.collections_30d?.collection_rate ?? null;
                return [
                  <RangeRow key={`${r.project_id}-o`} name={`${label}Occupancy`} value={pctNumber(o)} unit="%" at={o / 100} delay={0.3 + i * 0.1}
                    note={`${r.occupied_units} of ${r.units} units`} />,
                  <RangeRow key={`${r.project_id}-c`} name={`${label}Collected, 30 days`} value={pctNumber(c)} unit="%" at={(c ?? 0) / 100}
                    delay={0.36 + i * 0.1} note={r.collections_30d ? `${money(r.collections_30d.collected)} of ${money(r.collections_30d.billed)}` : "No access"} />,
                  <RangeRow key={`${r.project_id}-s`} name={`${label}Resolved on time`} value={pctNumber(r.sla_compliance_pct)} unit="%"
                    at={(r.sla_compliance_pct ?? 0) / 100} delay={0.42 + i * 0.1} note={`${r.resolved_30d} resolved in 30 days`} />,
                ];
              })}
            </div>
          </SignalCard>
        </BoardGrid>
      )}

      {view === "operations" && (
        <BoardGrid viewKey="operations">
          {ops.isLoading && <div className="md:col-span-12"><Spinner /></div>}
          {ops.error && <div className="md:col-span-12"><ErrorNote error={ops.error} /></div>}
          {ops.data && (() => {
            const o = ops.data;
            const days = fillDays(o.requests_per_day, 30);
            const raised = sum(days, (d) => d.raised);
            const statuses = Object.entries(o.requests_by_status).sort((a, b) => b[1] - a[1]);
            const wo = Object.entries(o.work_orders_by_status).sort((a, b) => b[1] - a[1]);
            const maxCat = Math.max(1, ...o.requests_by_category.map((c) => c.count));
            return <>
              <SignalCard background={SIGNAL.canvas} delay={0.06} className="!p-2 md:col-span-12">
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
                  {statuses.slice(0, 5).map(([s, n], i) => (
                    <SignalTile key={s} label={humanize(s)} delay={0.12 + i * 0.06}
                      state={s === "open" ? SIGNAL.amber : s === "closed" || s === "resolved" ? SIGNAL.acid : SIGNAL.stone}>
                      <Figure value={String(n)} size="sm" delay={0.25 + i * 0.05} />
                    </SignalTile>
                  ))}
                </div>
              </SignalCard>

              <SignalCard delay={0.12} className="min-h-[300px] md:col-span-7">
                <CardHead kicker="Thirty days" title="Requests raised per day" sub={`${raised} requests in the last 30 days.`}
                  right={links.requests ? <CardLink to={links.requests} label="Requests" /> : undefined} />
                <Columns gap={4} height={150} summary={days.map((d) => `${d.date}: ${d.raised}`).join(", ")}
                  items={days.map((d, i) => ({ label: dayLabel(d.date), title: `${d.date}: ${d.raised}`,
                    parts: [{ key: "raised", value: d.raised, color: i === days.length - 1 ? SIGNAL.acid : SIGNAL.ink }] }))} />
              </SignalCard>

              <SignalCard background={MESH.clay} grain dark delay={0.18} className="min-h-[300px] md:col-span-5">
                <CardHead kicker="Field work" title="Contractor jobs" sub="Repairs instructed to contractors."
                  right={links.workOrders ? <CardLink to={links.workOrders} label="Work orders" /> : undefined} />
                <div className="mt-5"><Figure value={String(num(t.open_work_orders))} unit="open" size="lg" delay={0.4} /></div>
                <div className="mt-auto flex flex-wrap gap-1.5 pt-6">
                  {wo.length ? wo.map(([s, n]) => <Chip key={s}>{humanize(s)} · {n}</Chip>) : <Chip>No work orders</Chip>}
                </div>
              </SignalCard>

              <SignalCard delay={0.24} className="md:col-span-12">
                <CardHead kicker="Categories" title="What homeowners report" sub="Repairs by category in the last 30 days, against the most common one." />
                <div className="mt-7 grid gap-x-10 gap-y-7 sm:grid-cols-2 lg:grid-cols-3">
                  {o.requests_by_category.slice(0, 9).map((c, i) => (
                    <RangeRow key={c.category} name={c.category} value={String(c.count)} at={c.count / maxCat} delay={0.3 + i * 0.05}
                      note={raised ? `${pctNumber((100 * c.count) / Math.max(1, sum(o.requests_by_category, (x) => x.count)), 0)}% of requests` : undefined} />
                  ))}
                </div>
              </SignalCard>
            </>;
          })()}
        </BoardGrid>
      )}
    </SignalBoard>
  );
}
