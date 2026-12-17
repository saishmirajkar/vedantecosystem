/** Team & vendors: the people and firms the manager gives jobs to. Nobody here signs in; the manager records their
 *  work from Work orders and the request view. */
import { useState } from "react";
import { patch, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList } from "@/lib/data";
import { humanize } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Field, Input, Modal, PageHeader } from "@/components/ui";
import { Feedback } from "@/components/Feedback";
import { cn } from "@/lib/utils";

interface Partner {
  [key: string]: unknown;
  id: string; name: string; contact_name: string | null; phone: string | null; services: string[];
  is_active: boolean; is_in_house: boolean; is_individual: boolean;
}
type Kind = "staff" | "vendor";
interface Draft { name: string; contact_name: string; phone: string; services: string[] }
const EMPTY: Draft = { name: "", contact_name: "", phone: "", services: [] };

function SkillPicker({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const cats = useList<{ code: string; name: string }>("cats", "/ticket-categories");
  return (
    <div className="flex flex-wrap gap-1.5">
      {(cats.rows ?? []).filter((c) => c.code !== "other").map((c) => {
        const on = value.includes(c.code);
        return (
          <button key={c.code} type="button" aria-pressed={on}
            onClick={() => onChange(on ? value.filter((v) => v !== c.code) : [...value, c.code])}
            className={cn("rounded-full px-3 py-1 text-[13px] ring-1 ring-black/10 transition-colors",
              on ? "bg-ink text-white ring-ink" : "bg-white hover:bg-cell")}>{c.name}</button>
        );
      })}
    </div>
  );
}

function PartnerFields({ kind, d, set }: { kind: Kind; d: Draft; set: (d: Draft) => void }) {
  return (
    <>
      <Field label={kind === "staff" ? "Name" : "Firm name"}>
        <Input value={d.name} maxLength={200} placeholder={kind === "staff" ? "e.g. Ramesh Patil" : "e.g. Shree Sai Plumbing Works"}
          onChange={(e) => set({ ...d, name: e.target.value })} /></Field>
      <div className="grid gap-3 sm:grid-cols-2">
        {kind === "vendor" && <Field label="Contact person (optional)">
          <Input value={d.contact_name} onChange={(e) => set({ ...d, contact_name: e.target.value })} /></Field>}
        <Field label="Phone (optional)"><Input type="tel" value={d.phone} onChange={(e) => set({ ...d, phone: e.target.value })} /></Field>
      </div>
      <Field label={kind === "staff" ? "Skills" : "Services"} hint="Used to suggest who fits a request.">
        <SkillPicker value={d.services} onChange={(services) => set({ ...d, services })} /></Field>
    </>
  );
}

const body = (kind: Kind, d: Draft) => ({
  name: d.name.trim(), phone: d.phone.trim() || null, services: d.services,
  ...(kind === "vendor" ? { contact_name: d.contact_name.trim() || null } : {}),
});

function AddCard({ kind }: { kind: Kind }) {
  const act = useAct();
  const [d, setD] = useState<Draft>(EMPTY);
  const save = () => act.run(async () => {
    await post("/vendors", { ...body(kind, d), ...(kind === "staff" ? { is_in_house: true, is_individual: true } : {}) });
    setD(EMPTY);
  }, kind === "staff" ? "Added to the in-house team" : "Vendor added");
  return (
    <Card title={kind === "staff" ? "Add in-house staff" : "Add a vendor firm"}>
      <div className="space-y-3">
        <PartnerFields kind={kind} d={d} set={setD} />
        <Button disabled={d.name.trim().length < 2} loading={act.pending} onClick={save}>
          {kind === "staff" ? "Add to team" : "Add vendor"}</Button>
        <Feedback error={act.error} notice={act.notice} />
      </div>
    </Card>
  );
}

function EditModal({ p, onClose }: { p: Partner; onClose: () => void }) {
  const kind: Kind = p.is_individual ? "staff" : "vendor";
  const act = useAct();
  const [d, setD] = useState<Draft>({ name: p.name, contact_name: p.contact_name ?? "", phone: p.phone ?? "", services: p.services });
  return (
    <Modal open onClose={onClose} title={`Edit ${p.name}`}
      footer={<Button disabled={d.name.trim().length < 2} loading={act.pending}
        onClick={() => act.run(async () => { await patch(`/vendors/${p.id}`, body(kind, d)); onClose(); }, "Saved")}>Save</Button>}>
      <PartnerFields kind={kind} d={d} set={setD} />
      <Feedback error={act.error} notice={null} />
    </Modal>
  );
}

export default function Team() {
  const { projectId } = useAuth();
  const all = useList<Partner>("vendors", "/vendors");
  const load = useList<{ vendor_id: string; open_jobs: number }>("assignees", `/projects/${projectId ?? ""}/work-order-assignees`,
    undefined, { enabled: Boolean(projectId) });
  const act = useAct();
  const [editing, setEditing] = useState<Partner | null>(null);
  const cats = useList<{ code: string; name: string }>("cats", "/ticket-categories");
  const open = new Map((load.rows ?? []).map((r) => [r.vendor_id, r.open_jobs]));
  const rows = all.rows;
  const team = rows?.filter((p) => p.is_in_house).sort((a, b) => Number(a.is_individual) - Number(b.is_individual) || (a.name < b.name ? -1 : 1));
  const vendors = rows?.filter((p) => !p.is_in_house);
  const toggle = (p: Partner) => act.run(() => patch(`/vendors/${p.id}`, { is_active: !p.is_active }),
    p.is_active ? `${p.name} will no longer be offered for new jobs` : `${p.name} is available again`);
  const catName = new Map((cats.rows ?? []).map((c) => [c.code, c.name]));
  const columns = (kind: Kind) => [
    { key: "name", label: "Name", render: (p: Partner) => <span>{p.name}
      {p.is_in_house && !p.is_individual && <span className="block text-xs text-slate-500">Whole team, when no one person is named</span>}
      {p.contact_name && <span className="block text-xs text-slate-500">{p.contact_name}</span>}</span> },
    { key: "services", label: kind === "staff" ? "Skills" : "Services", render: (p: Partner) => p.services.map((c) => catName.get(c) ?? humanize(c)).join(", ") || "—" },
    { key: "phone", label: "Phone", render: (p: Partner) => p.phone ?? "—" },
    { key: "open", label: "Open jobs", render: (p: Partner) => <span className="font-figure">{open.get(p.id) ?? 0}</span> },
    { key: "is_active", label: "Status", render: (p: Partner) => p.is_active ? <Badge tone="green">Active</Badge> : <Badge>Inactive</Badge> },
    { key: "x", label: "", render: (p: Partner) => p.is_in_house && !p.is_individual ? null : (
      <div className="flex gap-1 whitespace-nowrap">
        <Button size="sm" variant="secondary" onClick={() => setEditing(p)}>Edit</Button>
        <Button size="sm" variant="ghost" onClick={() => toggle(p)}>{p.is_active ? "Deactivate" : "Reactivate"}</Button>
      </div>) },
  ];
  return (
    <div className="space-y-5">
      <PageHeader title="Team & vendors"
        subtitle="The people and firms you give jobs to. Nobody here signs in: you record their visits and work from Work orders." />
      <Feedback error={act.error} notice={act.notice} />
      <div className="grid gap-5 lg:grid-cols-2">
        <AddCard kind="staff" />
        <AddCard kind="vendor" />
      </div>
      <Card title="In-house team">
        <DataTable rows={team} columns={columns("staff")} empty="No in-house staff yet." />
      </Card>
      <Card title="Vendor firms">
        <DataTable rows={vendors} columns={columns("vendor")} empty="No vendors yet." />
      </Card>
      {editing && <EditModal p={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
