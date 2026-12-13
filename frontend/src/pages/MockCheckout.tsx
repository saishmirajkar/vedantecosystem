import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { post } from "@/lib/api";
import { useGet } from "@/lib/data";
import { money } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, Spinner, StatusBadge } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

/** Sandbox checkout. Simulates the gateway callback through the same signed webhook path a real gateway uses. */
export default function MockCheckout() {
  const { orderId = "" } = useParams();
  const q = useGet<{ number: string; amount: string; status: string; unit_number: string; notice: string }>(
    "checkout", `/billing/mock-checkout/${orderId}`);
  const act = useAct();
  const [done, setDone] = useState<string | null>(null);
  const finish = (outcome: "success" | "failure") => act.run(async () => {
    const p = await post<{ status: string }>(`/billing/mock-checkout/${orderId}/complete`, { outcome });
    setDone(p.status);
  });
  return (
    <div className="mx-auto max-w-md px-4 py-10">
      <Card title={<span>Payment <Badge tone="violet">SANDBOX</Badge></span>}>
        {q.isLoading && <Spinner />}
        {q.error && <Feedback error={(q.error as Error).message} notice={null} />}
        {q.data && (
          <div className="space-y-3">
            <p className="text-sm text-slate-600">{q.data.notice}</p>
            <p className="font-figure text-[56px] leading-none">{money(q.data.amount)}</p>
            <p className="text-sm">{q.data.number} · Unit {q.data.unit_number}</p>
            <StatusBadge status={done ?? q.data.status} />
            {!done && q.data.status === "pending" && (
              <div className="flex gap-2">
                <Button loading={act.pending} onClick={() => finish("success")}>Simulate success</Button>
                <Button variant="secondary" disabled={act.pending} onClick={() => finish("failure")}>Simulate failure</Button>
              </div>
            )}
            <Feedback error={act.error} notice={null} />
            <Link to="/r/billing" className="block text-sm font-medium underline underline-offset-4">Back to dues</Link>
          </div>
        )}
      </Card>
    </div>
  );
}
