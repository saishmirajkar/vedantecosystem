import { useAuth } from "@/lib/auth";
import { useGet } from "@/lib/data";
import { Card, DataTable } from "@/components/ui";
import { OperationsBoard, type Portfolio as PortfolioData } from "@/features/dashboard/OperationsBoard";

const pct = (v: unknown) => (v === null || v === undefined ? "—" : `${Number(v).toFixed(1)}%`);

export default function Portfolio() {
  const { projectId } = useAuth();
  // Same query key as the board, so this reuses its data instead of fetching twice.
  const q = useGet<PortfolioData>("portfolio", "/reports/portfolio", { project_id: projectId });
  return (
    <div className="space-y-5">
      <OperationsBoard base="/o" />
      {q.data && (
        <Card title="Projects">
          <DataTable rows={q.data.projects as unknown as Record<string, unknown>[]} columns={[
            { key: "project_name", label: "Project" }, { key: "units", label: "Units" },
            { key: "occupied_units", label: "Occupied" }, { key: "open_requests", label: "Open requests" },
            { key: "sla_breached_open", label: "Breached" }, { key: "sla_compliance_pct", label: "SLA met (30d)", render: (r) => pct(r.sla_compliance_pct) },
            { key: "avg_resolution_hours", label: "Avg resolution (h)" }, { key: "csat", label: "CSAT", render: (r) => r.csat == null ? "—" : `${Number(r.csat).toFixed(1)} / 5` },
            { key: "rate", label: "Collection rate", render: (r) => {
              const c = r.collections_30d as { collection_rate: number | null } | null;
              return c ? pct(c.collection_rate) : "—";
            } },
            { key: "service_orders_30d", label: "Service orders (30d)" }, { key: "concierge_requests_30d", label: "Concierge (30d)" },
          ]} />
        </Card>
      )}
    </div>
  );
}
