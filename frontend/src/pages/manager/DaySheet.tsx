import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, type Row } from "@/lib/data";
import { humanize, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Empty, Input, PageHeader } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

interface Sheet { orders: Row[]; item_totals: Record<string, string | number>; by_status: Record<string, number> }

export default function DaySheet() {
  const { projectId, me } = useAuth();
  const pid = projectId ?? me?.projects[0]?.id;
  const [day, setDay] = useState(todayISO());
  const [otp, setOtp] = useState<Record<string, string>>({});
  const q = useGet<Sheet>("daysheet", "/services/day-sheet", { project_id: pid, date: day }, { enabled: !!pid });
  const act = useAct();
  const go = (id: string, action: string) => act.run(() => post(`/services/orders/${id}/transition`, { action, reason: action === "fail" ? "Could not deliver" : null }), `Order: ${humanize(action)} done`);
  if (!pid) return <Empty>Select a project.</Empty>;
  return (
    <div className="space-y-4">
      <PageHeader title="Delivery day sheet" subtitle="Everything due for delivery or service on the chosen day."
        actions={<Input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label="Day" />} />
      {q.data && (
        <div className="grid gap-4 md:grid-cols-2">
          <Card title="Quantities to prepare">
            {Object.keys(q.data.item_totals).length === 0 ? <Empty>Nothing scheduled.</Empty> :
              <ul className="text-sm">{Object.entries(q.data.item_totals).map(([k, v]) => <li key={k} className="flex justify-between py-1"><span>{k}</span><strong>{String(v)}</strong></li>)}</ul>}
          </Card>
          <Card title="By status">
            <ul className="text-sm">{Object.entries(q.data.by_status).map(([k, v]) => <li key={k} className="flex justify-between py-1"><span>{humanize(k)}</span><strong>{v}</strong></li>)}</ul>
          </Card>
        </div>
      )}
      <Feedback error={act.error} notice={act.notice} />
      <Card title="Orders">
        <DataTable rows={q.data?.orders} empty="No orders for this day."
          columns={[{ key: "number", label: "Order" }, { key: "unit_number", label: "Unit" }, { key: "provider_name", label: "Provider" },
            { key: "items", label: "Items", render: (o) => ((o.items as Row[] | undefined) ?? []).map((x) => `${String(x.name)} × ${Number(x.quantity)}`).join(", ") },
            { key: "slot_label", label: "Slot" }, { key: "status", label: "Status" },
            { key: "x", label: "", render: (o) => {
              const id = String(o.id);
              return <div className="flex flex-wrap items-center gap-1">
                {o.status === "placed" && <Button size="sm" variant="secondary" onClick={() => go(id, "accept")}>Accept</Button>}
                {o.status === "accepted" && <Button size="sm" variant="secondary" onClick={() => go(id, "dispatch")}>Dispatch</Button>}
                {o.status === "out_for_delivery" && <>
                  <Input aria-label="Delivery code" placeholder="Code" className="w-20 py-1" value={otp[id] ?? ""} onChange={(e) => setOtp({ ...otp, [id]: e.target.value })} />
                  <Button size="sm" disabled={!otp[id]} onClick={() => act.run(() => post(`/services/orders/${id}/proof`, { otp: otp[id] }), "Delivered")}>Delivered</Button>
                  <Button size="sm" variant="ghost" onClick={() => go(id, "fail")}>Failed</Button>
                </>}
              </div>;
            } }]} />
      </Card>
    </div>
  );
}
