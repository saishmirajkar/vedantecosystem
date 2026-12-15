import { useState } from "react";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList, type Row } from "@/lib/data";
import { dateTime } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Button, Card, DataTable, Field, Input, Modal, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { RequestProgress, type Progress } from "@/features/requests/Progress";

function NewRequest({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: (msg: string) => void }) {
  const { unitId } = useAuth();
  const cats = useList<{ code: string; name: string }>("cats", "/ticket-categories");
  const [f, setF] = useState({ title: "", description: "", category_code: "", resident_urgency: "normal" });
  const act = useAct();
  const suggest = async () => {
    if (f.description.length < 5 || f.category_code) return;
    try {
      const s = await get<{ category_code?: string }>("/ticket-categories/suggest", { text: `${f.title} ${f.description}` });
      if (s.category_code) setF((x) => ({ ...x, category_code: s.category_code ?? "" }));
    } catch { /* suggestion is optional */ }
  };
  const submit = () => act.run(async () => {
    await post("/service-requests", { ...f, unit_id: unitId, category_code: f.category_code || null }, true);
    setF({ title: "", description: "", category_code: "", resident_urgency: "normal" });
    onDone("Request submitted. You'll be notified as it progresses.");
  });
  return (
    <Modal open={open} onClose={onClose} title="New service request"
      footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button loading={act.pending} disabled={!f.title || !f.description} onClick={submit}>Submit</Button></>}>
      <Field label="What's wrong?"><Input value={f.title} maxLength={200} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="Details"><Textarea value={f.description} onBlur={suggest} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <Field label="Category" hint="Leave blank and we will pick one from your description.">
        <Select value={f.category_code} placeholder="Auto-detect" onChange={(e) => setF({ ...f, category_code: e.target.value })}
          options={(cats.rows ?? []).map((c) => ({ value: c.code, label: c.name }))} /></Field>
      <Field label="Urgency">
        <Select value={f.resident_urgency} onChange={(e) => setF({ ...f, resident_urgency: e.target.value })}
          options={[{ value: "low", label: "Low" }, { value: "normal", label: "Normal" }, { value: "urgent", label: "Urgent" }]} /></Field>
      <Feedback error={act.error} notice={null} />
    </Modal>
  );
}

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const sr = useGet<Row & { comments: Row[]; progress: Progress }>("sr", `/service-requests/${id}`);
  const [comment, setComment] = useState("");
  const [rating, setRating] = useState("5");
  const act = useAct();
  const d = sr.data;
  return (
    <Modal open onClose={onClose} title={d ? `${String(d.number)} · ${String(d.title)}` : "Request"}>
      {d && (
        <>
          <div className="flex flex-wrap gap-2"><StatusBadge status={String(d.status)} />
            {!["resolved", "closed", "cancelled"].includes(String(d.status)) &&
              <span className="text-sm text-slate-500">Target: fixed by {dateTime(String(d.resolution_due_at ?? ""))}</span>}</div>
          <p className="text-sm">{String(d.description)}</p>
          <RequestProgress progress={d.progress} />
          {d.status === "resolved" && (
            <Card title="Was this fixed?">
              <div className="flex flex-wrap items-end gap-2">
                <Field label="Rating"><Select value={rating} onChange={(e) => setRating(e.target.value)}
                  options={["5", "4", "3", "2", "1"].map((v) => ({ value: v, label: `${v} ★` }))} /></Field>
                <Button onClick={() => act.run(() => post(`/service-requests/${id}/confirm-resolution`, { rating: Number(rating) }), "Thanks for confirming")}>Confirm fixed</Button>
                <Button variant="secondary" onClick={() => act.run(() => post(`/service-requests/${id}/transition`, { action: "reopen", note: "Not fixed" }), "Request reopened")}>Not fixed, reopen</Button>
              </div>
            </Card>
          )}
          <div className="space-y-2">
            {d.comments.map((c) => (
              <div key={String(c.id)} className="rounded-[14px] bg-white p-3 text-sm">
                <p className="text-xs text-slate-500">{String(c.author_name ?? "")} · {dateTime(String(c.created_at))}</p>
                <p>{String(c.body)}</p>
              </div>
            ))}
          </div>
          <div className="flex gap-2">
            <Input value={comment} placeholder="Add a comment" onChange={(e) => setComment(e.target.value)} />
            <Button variant="secondary" disabled={!comment} loading={act.pending}
              onClick={() => act.run(async () => { await post(`/service-requests/${id}/comments`, { body: comment }); setComment(""); })}>Send</Button>
          </div>
          <Feedback error={act.error} notice={act.notice} />
        </>
      )}
    </Modal>
  );
}

export default function ResidentRequests() {
  const { unitId } = useAuth();
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const srs = useList("srs", "/service-requests", { unit_id: unitId, page_size: 50 }, { enabled: !!unitId });
  return (
    <div>
      <PageHeader title="Service requests" subtitle="Report a problem in your home or a common area and track it to closure."
        actions={<Button onClick={() => setCreating(true)}>New request</Button>} />
      <div className="mb-3"><Feedback error={null} notice={flash} /></div>
      <Card>
        <DataTable rows={srs.rows} onRow={(r) => setOpen(String(r.id))} empty="No requests yet."
          columns={[{ key: "number", label: "Number" }, { key: "title", label: "Title" }, { key: "category_name", label: "Category" },
            { key: "priority", label: "Priority" }, { key: "status", label: "Status" }, { key: "created_at", label: "Raised" }]} />
      </Card>
      <NewRequest open={creating} onClose={() => setCreating(false)} onDone={(m) => { setCreating(false); setFlash(m); }} />
      {open && <Detail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
