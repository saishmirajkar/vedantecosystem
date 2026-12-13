import { useEffect, useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList, type Row } from "@/lib/data";
import { date, humanize, money, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { lineTotal } from "@/lib/pricing";
import { Button, Card, DataTable, Empty, Field, Input, Modal, PageHeader, Select, StatusBadge, Tabs } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

interface Item { id: string; name: string; provider_id: string; provider_name: string; category_code: string; price: string;
  tax_rate: string; unit_of_measure: string; subscribable: boolean; description: string | null; lead_time_hours: number;
  is_visit: boolean }
interface Slot { id: string; start_time: string; end_time: string; available: boolean; remaining: number }

function OrderModal({ item, projectId, unitId, onClose, onDone }: { item: Item; projectId: string; unitId: string; onClose: () => void;
  onDone: (msg: string) => void }) {
  const [mode, setMode] = useState<"once" | "subscribe">("once");
  const [qty, setQty] = useState(1);
  const [day, setDay] = useState(todayISO(1));
  const [slot, setSlot] = useState("");
  const [freq, setFreq] = useState("daily");
  const slots = useList<Slot>("slots", "/services/slots", { project_id: projectId, provider_id: item.provider_id, date: day,
    catalog_item_id: item.id });
  const act = useAct();
  const free = (slots.rows ?? []).filter((s) => s.available);
  // preselect the first free slot; a visit service cannot be booked without one
  useEffect(() => { if (!free.some((s) => s.id === slot)) setSlot(free[0]?.id ?? ""); }, [slots.rows]); // eslint-disable-line react-hooks/exhaustive-deps
  const slotMissing = mode === "once" && (slots.isLoading || (item.is_visit && !slot));
  const total = lineTotal(Number(item.price), qty, Number(item.tax_rate));
  const submit = () => act.run(async () => {
    if (mode === "once") {
      await post("/services/orders", { unit_id: unitId, items: [{ catalog_item_id: item.id, quantity: qty }], scheduled_date: day,
        slot_id: slot || null, expected_total: total.toFixed(2) }, true);
    } else {
      await post("/services/subscriptions", { unit_id: unitId, catalog_item_id: item.id, quantity: qty, frequency: freq,
        start_date: day, expected_unit_total: total.toFixed(2) }, true);
    }
    onDone(mode === "once" ? `Order placed · ${money(total)}` : "Subscription started");
  });
  return (
    <Modal open onClose={onClose} title={item.name}
      footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button loading={act.pending} disabled={slotMissing || qty <= 0} onClick={submit}>{mode === "once" ? `Place order · ${money(total)}` : `Subscribe · ${money(total)} per delivery`}</Button></>}>
      <p className="text-sm text-slate-600">{item.provider_name} · {money(item.price)} per {item.unit_of_measure}
        {Number(item.tax_rate) ? ` + ${item.tax_rate}% tax` : ""}</p>
      {item.subscribable && <Tabs value={mode} onChange={setMode} tabs={[{ value: "once", label: "One-time" }, { value: "subscribe", label: "Subscribe" }]} />}
      <div className="grid grid-cols-2 gap-3">
        <Field label={`Quantity (${item.unit_of_measure})`}><Input type="number" min={1} step="any" value={qty} onChange={(e) => setQty(Number(e.target.value))} /></Field>
        <Field label={mode === "once" ? "Date" : "Start date"}><Input type="date" min={todayISO()} value={day} onChange={(e) => setDay(e.target.value)} /></Field>
      </div>
      {mode === "once" && free.length > 0 && (
        <Field label="Slot"><Select value={slot} placeholder={item.is_visit ? undefined : "Any time"} onChange={(e) => setSlot(e.target.value)}
          options={free.map((s) => ({ value: s.id, label: `${s.start_time.slice(0, 5)}–${s.end_time.slice(0, 5)} (${s.remaining} left)` }))} /></Field>
      )}
      {mode === "once" && !slots.isLoading && free.length === 0 && item.is_visit && (
        <p className="text-sm text-amber-700">No free slots on this date. Try another day.</p>
      )}
      {mode === "subscribe" && (
        <Field label="Frequency"><Select value={freq} onChange={(e) => setFreq(e.target.value)}
          options={["daily", "alternate_days", "weekly", "fortnightly", "monthly"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
      )}
      <p className="text-xs text-slate-500">Charges are added to your monthly dues after delivery.</p>
      <Feedback error={act.error} notice={null} />
    </Modal>
  );
}

function SubscriptionActions({ s }: { s: Row }) {
  const act = useAct();
  const [skip, setSkip] = useState(String((s.next_deliveries as string[] | undefined)?.[0] ?? todayISO(1)));
  const id = String(s.id);
  return (
    <div className="flex flex-wrap items-center gap-2">
      {s.status === "active" && <>
        <Input type="date" value={skip} className="w-40" onChange={(e) => setSkip(e.target.value)} aria-label="Date to skip" />
        <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/services/subscriptions/${id}/skip`, { date: skip }), "Delivery skipped")}>Skip date</Button>
        <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/services/subscriptions/${id}/pause`, { start_date: todayISO(1) }), "Paused")}>Pause</Button>
      </>}
      {s.status === "paused" && <Button size="sm" variant="secondary" onClick={() => act.run(() => post(`/services/subscriptions/${id}/resume`), "Resumed")}>Resume</Button>}
      {["active", "paused"].includes(String(s.status)) &&
        <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/services/subscriptions/${id}/cancel`), "Cancelled")}>Cancel</Button>}
      <Feedback error={act.error} notice={act.notice} />
    </div>
  );
}

export default function ResidentServices() {
  const { me, unitId } = useAuth();
  const unit = me?.units.find((u) => u.unit_id === unitId);
  const [tab, setTab] = useState<"shop" | "orders" | "subscriptions">("shop");
  const [cat, setCat] = useState("");
  const [item, setItem] = useState<Item | null>(null);
  const cats = useList<{ code: string; name: string }>("svc-cats", "/services/categories");
  const catalog = useList<Item>("catalog", "/services/catalog", { project_id: unit?.project_id, category: cat || undefined }, { enabled: !!unit });
  const orders = useList("orders", "/services/orders", { unit_id: unitId, page_size: 50 }, { enabled: !!unitId });
  const subs = useList("subs", "/services/subscriptions", { unit_id: unitId }, { enabled: !!unitId });
  const act = useAct();
  const [rate, setRate] = useState<Row | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  if (!unit) return <Empty>No unit linked.</Empty>;
  return (
    <div>
      <PageHeader title="Essential services" subtitle="Milk, groceries, laundry, car wash, cleaning and more from approved providers." />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "shop", label: "Order" }, { value: "orders", label: "My orders" }, { value: "subscriptions", label: "Subscriptions" }]} />
      <Feedback error={act.error} notice={act.notice ?? flash} />
      {tab === "shop" && (
        <>
          <div className="mb-3 flex flex-wrap gap-2">
            <Button size="sm" variant={cat === "" ? "primary" : "secondary"} onClick={() => setCat("")}>All</Button>
            {(cats.rows ?? []).map((c) => <Button key={c.code} size="sm" variant={cat === c.code ? "primary" : "secondary"} onClick={() => setCat(c.code)}>{c.name}</Button>)}
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {(catalog.rows ?? []).map((i) => (
              <button key={i.id} onClick={() => setItem(i)} className="rounded-[24px] bg-card p-5 text-left ring-1 ring-transparent transition hover:bg-white hover:ring-black/10 focus-visible:outline-2 focus-visible:outline-ink">
                <p className="font-medium">{i.name}</p>
                <p className="text-sm text-slate-500">{i.provider_name}</p>
                <p className="mt-1 text-sm">{money(i.price)} / {i.unit_of_measure}{i.subscribable ? " · subscribable" : ""}</p>
              </button>
            ))}
          </div>
          {catalog.rows?.length === 0 && <Empty>No services available in this category yet.</Empty>}
        </>
      )}
      {tab === "orders" && (
        <Card>
          <DataTable rows={orders.rows} empty="No orders yet."
            columns={[{ key: "number", label: "Order" }, { key: "provider_name", label: "Provider" },
              { key: "items", label: "Items", render: (o) => (o.items as Row[]).map((x) => `${String(x.name)} × ${Number(x.quantity)}`).join(", ") },
              { key: "scheduled_date", label: "Date" }, { key: "total", label: "Total" }, { key: "status", label: "Status" },
              { key: "x", label: "", render: (o) => o.status === "placed" || o.status === "accepted" ?
                <Button size="sm" variant="ghost" onClick={() => act.run(() => post(`/services/orders/${String(o.id)}/transition`, { action: "cancel" }), "Order cancelled")}>Cancel</Button> :
                o.status === "delivered" && !o.rating ? <Button size="sm" variant="secondary" onClick={() => setRate(o)}>Confirm</Button> : null }]} />
        </Card>
      )}
      {tab === "subscriptions" && (
        <div className="space-y-3">
          {(subs.rows ?? []).map((s) => (
            <Card key={String(s.id)} title={`${String(s.item_name)} × ${Number(s.quantity)}`} actions={<StatusBadge status={String(s.status)} />}>
              <p className="mb-2 text-sm text-slate-600">{humanize(String(s.frequency))} · {money(String(s.per_delivery_total))} per delivery
                {(s.next_deliveries as string[]).length ? ` · next ${(s.next_deliveries as string[]).map(date).join(", ")}` : ""}</p>
              <SubscriptionActions s={s} />
            </Card>
          ))}
          {subs.rows?.length === 0 && <Empty>No subscriptions.</Empty>}
        </div>
      )}
      {item && <OrderModal item={item} projectId={unit.project_id} unitId={unit.unit_id} onClose={() => setItem(null)}
        onDone={(m) => { setItem(null); setFlash(m); }} />}
      {rate && (
        <Modal open onClose={() => setRate(null)} title={`Confirm ${String(rate.number)}`}>
          <p className="text-sm">Did you receive this order in good condition?</p>
          <div className="flex gap-2">{[5, 4, 3, 2, 1].map((n) => (
            <Button key={n} size="sm" variant="secondary" onClick={() => act.run(async () => {
              await post(`/services/orders/${String(rate.id)}/confirm`, { rating: n }); setRate(null); }, "Thanks for the feedback")}>{n} ★</Button>))}</div>
        </Modal>
      )}
    </div>
  );
}
