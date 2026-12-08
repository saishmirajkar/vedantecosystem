import { useState } from "react";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList } from "@/lib/data";
import { humanize, localDateTime, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Empty, Field, Input, PageHeader, Select, Tabs, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

type Tab = "notices" | "incidents" | "bookings" | "polls";

function Notices({ projectId }: { projectId: string }) {
  const { can } = useAuth();
  const q = useList("notices", "/notices", { project_id: projectId, include_all: true });
  const [f, setF] = useState({ title: "", body: "", category: "general", is_urgent: false, is_pinned: false });
  const act = useAct();
  return (
    <div className="grid gap-4 lg:grid-cols-[24rem_1fr]">
      {can("publish_notice") && <Card title="Publish a notice">
        <div className="space-y-3">
          <Field label="Title"><Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Message"><Textarea rows={5} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></Field>
          <Field label="Category"><Select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}
            options={["general", "maintenance", "security", "event", "billing", "emergency"].map((v) => ({ value: v, label: humanize(v) }))} /></Field>
          <div className="flex gap-4 text-sm">
            <label className="flex items-center gap-1"><input type="checkbox" checked={f.is_urgent} onChange={(e) => setF({ ...f, is_urgent: e.target.checked })} /> Urgent</label>
            <label className="flex items-center gap-1"><input type="checkbox" checked={f.is_pinned} onChange={(e) => setF({ ...f, is_pinned: e.target.checked })} /> Pinned</label>
          </div>
          <Button disabled={!f.title || !f.body} loading={act.pending} onClick={() => act.run(async () => {
            await post("/notices", { ...f, project_id: projectId, audience: { scope: "all", tower_ids: [] } });
            setF({ ...f, title: "", body: "" }); }, "Notice published to residents")}>Publish to all residents</Button>
          <Feedback error={act.error} notice={act.notice} />
        </div>
      </Card>}
      <Card title="Notices">
        <DataTable rows={q.rows} empty="No notices." columns={[{ key: "title", label: "Title" }, { key: "category", label: "Category" },
          { key: "status", label: "Status" }, { key: "recipients_count", label: "Recipients" }, { key: "publish_at", label: "Published" }]} />
      </Card>
    </div>
  );
}

function Incidents({ projectId }: { projectId: string }) {
  const q = useList("incidents", "/incidents", { project_id: projectId, page_size: 100 });
  const act = useAct();
  const go = (id: string, action: string) => act.run(() => post(`/incidents/${id}/transition`, { action, resolution: action === "resolve" ? "Resolved by management" : null }), `Incident: ${action} done`);
  return (
    <Card>
      <Feedback error={act.error} notice={act.notice} />
      <DataTable rows={q.rows} empty="No incidents." columns={[{ key: "number", label: "Number" }, { key: "incident_type", label: "Type" },
        { key: "severity", label: "Severity" }, { key: "description", label: "Details" }, { key: "location", label: "Where" }, { key: "status", label: "Status" },
        { key: "x", label: "", render: (i) => <div className="flex gap-1">
          {i.status === "open" && <Button size="sm" variant="secondary" onClick={() => go(String(i.id), "acknowledge")}>Acknowledge</Button>}
          {["open", "acknowledged"].includes(String(i.status)) && <Button size="sm" variant="secondary" onClick={() => go(String(i.id), "resolve")}>Resolve</Button>}
          {i.status === "resolved" && <Button size="sm" variant="ghost" onClick={() => go(String(i.id), "close")}>Close</Button>}
        </div> }]} />
    </Card>
  );
}

function Bookings({ projectId }: { projectId: string }) {
  const q = useList("bookings", "/amenity-bookings", { project_id: projectId, upcoming: true, page_size: 100 });
  const act = useAct();
  const go = (id: string, a: string) => act.run(() => post(`/amenity-bookings/${id}/${a}`), `Booking: ${a} recorded`);
  return (
    <Card>
      <Feedback error={act.error} notice={act.notice} />
      <DataTable rows={q.rows} empty="No upcoming bookings." columns={[{ key: "amenity_name", label: "Amenity" }, { key: "unit_number", label: "Unit" },
        { key: "starts_at", label: "Starts" }, { key: "participants", label: "People" }, { key: "fee", label: "Fee" }, { key: "status", label: "Status" },
        { key: "x", label: "", render: (b) => b.status === "confirmed" ? <div className="flex gap-1">
          <Button size="sm" variant="secondary" onClick={() => go(String(b.id), "check-in")}>Check in</Button>
          <Button size="sm" variant="ghost" onClick={() => go(String(b.id), "no-show")}>No-show</Button></div> :
          b.status === "checked_in" ? <Button size="sm" variant="secondary" onClick={() => go(String(b.id), "complete")}>Complete</Button> : null }]} />
    </Card>
  );
}

function Polls({ projectId }: { projectId: string }) {
  const { can } = useAuth();
  const q = useList("polls", "/polls", { project_id: projectId });
  const [f, setF] = useState({ title: "", options: "Yes\nNo", closes: todayISO(7) });
  const act = useAct();
  return (
    <div className="grid gap-4 lg:grid-cols-[24rem_1fr]">
      {can("create_poll") && <Card title="New poll">
        <div className="space-y-3">
          <Field label="Question"><Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Options (one per line)"><Textarea value={f.options} onChange={(e) => setF({ ...f, options: e.target.value })} /></Field>
          <Field label="Closes on"><Input type="date" value={f.closes} onChange={(e) => setF({ ...f, closes: e.target.value })} /></Field>
          <Button disabled={!f.title} loading={act.pending} onClick={() => act.run(async () => {
            await post("/polls", { project_id: projectId, title: f.title, options: f.options.split("\n").map((o) => o.trim()).filter(Boolean),
              closes_at: localDateTime(f.closes, "23:59") });
            setF({ ...f, title: "" }); }, "Poll opened")}>Open poll</Button>
          <Feedback error={act.error} notice={act.notice} />
        </div>
      </Card>}
      <Card title="Polls">
        {(q.rows ?? []).length === 0 ? <Empty>No polls.</Empty> : <DataTable rows={q.rows} columns={[{ key: "title", label: "Question" },
          { key: "status", label: "Status" }, { key: "closes_at", label: "Closes" },
          { key: "x", label: "", render: (p) => p.status === "open" && can("create_poll") ? <Button size="sm" variant="ghost"
            onClick={() => act.run(() => post(`/polls/${String(p.poll_id)}/close`), "Poll closed")}>Close now</Button> : null }]} />}
      </Card>
    </div>
  );
}

export default function ManagerCommunity() {
  const { projectId, me } = useAuth();
  const pid = projectId ?? me?.projects[0]?.id ?? null;
  const [tab, setTab] = useState<Tab>("notices");
  if (!pid) return <Empty>Select a project.</Empty>;
  return (
    <div>
      <PageHeader title="Community" subtitle="Notices, incidents, amenity bookings and polls." />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "notices", label: "Notices" }, { value: "incidents", label: "Incidents" },
        { value: "bookings", label: "Bookings" }, { value: "polls", label: "Polls" }]} />
      {tab === "notices" && <Notices projectId={pid} />}
      {tab === "incidents" && <Incidents projectId={pid} />}
      {tab === "bookings" && <Bookings projectId={pid} />}
      {tab === "polls" && <Polls projectId={pid} />}
    </div>
  );
}
