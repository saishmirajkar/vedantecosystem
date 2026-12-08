import { useAuth } from "@/lib/auth";
import { useGet, type Row } from "@/lib/data";
import { dateTime, money } from "@/lib/format";
import { AiLabel, Card, DataTable, PageHeader, Spinner, Stat, ErrorNote } from "@/components/ui";
import { TrendChart } from "@/components/Charts";

interface Portfolio {
  generated_at: string;
  label: string;
  projects: (Row & { collections_30d: { billed: number; collected: number; collection_rate: number; outstanding: number; overdue: number } | null })[];
  totals: Record<string, number>;
  collections_trend: { month: string; billed: number; collected: number }[];
}

const pct = (v: unknown) => (v === null || v === undefined ? "—" : `${Number(v).toFixed(1)}%`);

export default function Portfolio() {
  const { projectId } = useAuth();
  const q = useGet<Portfolio>("portfolio", "/reports/portfolio", { project_id: projectId });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorNote error={q.error} />;
  const p = q.data!;
  const coll = p.projects.reduce((a, r) => ({ billed: a.billed + (r.collections_30d?.billed ?? 0),
    collected: a.collected + (r.collections_30d?.collected ?? 0), outstanding: a.outstanding + (r.collections_30d?.outstanding ?? 0) }),
  { billed: 0, collected: 0, outstanding: 0 });
  const occ = p.totals.units ? (100 * (p.totals.occupied_units ?? 0)) / p.totals.units : null;
  return (
    <div className="space-y-5">
      <PageHeader title="Portfolio" subtitle={`Calculated from live records · ${dateTime(p.generated_at)}`} actions={<AiLabel label={p.label} />} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="Units" value={p.totals.units ?? 0} hint={`${pct(occ)} occupied`} />
        <Stat label="Open requests" value={p.totals.open_requests ?? 0} />
        <Stat label="SLA breached (open)" value={p.totals.sla_breached_open ?? 0} tone={(p.totals.sla_breached_open ?? 0) > 0 ? "red" : undefined} />
        <Stat label="Collected (30 days)" value={money(coll.collected)} hint={`of ${money(coll.billed)} billed`} />
        <Stat label="Outstanding" value={money(coll.outstanding)} tone={coll.outstanding > 0 ? "amber" : undefined} />
      </div>
      <Card title="Collections, last 6 months"><TrendChart data={p.collections_trend} x="month" series={["billed", "collected"]} currency /></Card>
      <Card title="Projects">
        <DataTable rows={p.projects} columns={[
          { key: "project_name", label: "Project" }, { key: "units", label: "Units" },
          { key: "occupied_units", label: "Occupied" }, { key: "open_requests", label: "Open requests" },
          { key: "sla_breached_open", label: "Breached" }, { key: "sla_compliance_pct", label: "SLA met (30d)", render: (r) => pct(r.sla_compliance_pct) },
          { key: "avg_resolution_hours", label: "Avg resolution (h)" }, { key: "csat", label: "CSAT", render: (r) => r.csat == null ? "—" : `${Number(r.csat).toFixed(1)} / 5` },
          { key: "rate", label: "Collection rate", render: (r) => r.collections_30d ? pct(r.collections_30d.collection_rate) : "—" },
          { key: "service_orders_30d", label: "Service orders (30d)" }, { key: "concierge_requests_30d", label: "Concierge (30d)" },
        ]} />
      </Card>
    </div>
  );
}
