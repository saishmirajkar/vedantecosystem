import { Link } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { humanize, money } from "@/lib/format";
import { Card, DataTable, PageHeader, Spinner, Stat } from "@/components/ui";
import { Bars } from "@/components/Charts";

interface Ops { requests_by_status: Record<string, number>; requests_by_category: { category: string; count: number }[];
  requests_per_day: { date: string; raised: number }[]; work_orders_by_status: Record<string, number> }

export default function ManagerDashboard() {
  const { projectId, can } = useAuth();
  const reports = can("view_reports") || can("view_portfolio_analytics");
  const ops = useGet<Ops>("ops", "/reports/operations", { project_id: projectId, days: 30 }, { enabled: reports });
  const port = useGet<{ totals: Record<string, number>; projects: Row[] }>("portfolio", "/reports/portfolio", { project_id: projectId }, { enabled: reports });
  const breached = useList("srs", "/service-requests", { project_id: projectId, breached: true, page_size: 10 }, { enabled: can("view_tickets") });
  const approvals = useList("approvals", "/approvals", { status: "pending", project_id: projectId }, { enabled: can("view_approvals") });
  const coll = port.data?.projects.reduce<{ collected: number; outstanding: number }>((a, r) => {
    const c = r.collections_30d as { collected: number; outstanding: number } | null;
    return { collected: a.collected + (c?.collected ?? 0), outstanding: a.outstanding + (c?.outstanding ?? 0) };
  }, { collected: 0, outstanding: 0 });
  return (
    <div className="space-y-5">
      <PageHeader title="Operations dashboard" subtitle="Last 30 days, calculated from live records." />
      {reports && !port.data ? <Spinner /> : null}
      {port.data && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Stat label="Open requests" value={port.data.totals.open_requests ?? 0} />
          <Stat label="SLA breached" value={port.data.totals.sla_breached_open ?? 0} tone={(port.data.totals.sla_breached_open ?? 0) > 0 ? "red" : undefined} />
          <Stat label="Open work orders" value={port.data.totals.open_work_orders ?? 0} />
          <Stat label="Open incidents" value={port.data.totals.open_incidents ?? 0} />
          <Stat label="Collected (30d)" value={coll ? money(coll.collected) : "—"} hint={coll ? `${money(coll.outstanding)} outstanding` : undefined} />
        </div>
      )}
      {ops.data && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Requests raised per day"><Bars data={ops.data.requests_per_day} x="date" y="raised" /></Card>
          <Card title="Requests by category"><Bars horizontal data={ops.data.requests_by_category.slice(0, 8)} x="category" y="count" /></Card>
          <Card title="Requests by status">
            <ul className="grid grid-cols-2 gap-2 text-sm">{Object.entries(ops.data.requests_by_status).map(([k, v]) => (
              <li key={k} className="flex justify-between rounded bg-slate-50 px-3 py-2"><span>{humanize(k)}</span><strong>{v}</strong></li>))}</ul>
          </Card>
          <Card title="Work orders by status">
            <ul className="grid grid-cols-2 gap-2 text-sm">{Object.entries(ops.data.work_orders_by_status).map(([k, v]) => (
              <li key={k} className="flex justify-between rounded bg-slate-50 px-3 py-2"><span>{humanize(k)}</span><strong>{v}</strong></li>))}</ul>
          </Card>
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        {can("view_tickets") && <Card title="SLA breached requests" actions={<Link className="text-sm text-brand" to="/m/requests">All requests</Link>}>
          <DataTable rows={breached.rows} empty="No breached requests. 🎉" columns={[{ key: "number", label: "Number" }, { key: "unit_number", label: "Unit" },
            { key: "title", label: "Title" }, { key: "status", label: "Status" }]} />
        </Card>}
        {can("view_approvals") && <Card title="Pending approvals" actions={<Link className="text-sm text-brand" to="/m/approvals">Review</Link>}>
          <DataTable rows={approvals.rows} empty="Nothing waiting." columns={[{ key: "title", label: "Action" }, { key: "amount", label: "Amount" },
            { key: "requested_by_name", label: "Requested by" }]} />
        </Card>}
      </div>
    </div>
  );
}
