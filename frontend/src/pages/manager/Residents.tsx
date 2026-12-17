/** Residents: every flat with its owners, tenant and family. The manager adds people here; each person added with a
 *  phone or email gets a sign-in link the manager can copy or send on WhatsApp. */
import { useMemo, useState } from "react";
import { del, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useGet, useList } from "@/lib/data";
import { date as fmtDate, humanize, todayISO } from "@/lib/format";
import { useAct } from "@/lib/mutate";
import { Badge, Button, Card, DataTable, Field, Input, Modal, PageHeader, Select, Spinner } from "@/components/ui";
import { Feedback } from "@/components/Feedback";

interface FlatRow {
  [key: string]: unknown;
  unit_id: string; unit_number: string; tower_name: string | null; floor: number | null; status: string;
  owners: { name: string; resides: boolean }[];
  tenant: { name: string; status: string; lease_end: string | null } | null;
  people: number; not_signed_in: number;
}
type Login = "none" | "active" | "invited" | "invite_expired" | null;
interface Owner { id: string; user_id: string; full_name: string; resides: boolean; from_date: string; to_date: string | null;
  phone: string | null; email: string | null; login: Login }
interface Tenancy { id: string; tenant_user_id: string; tenant_name: string; lease_start: string; lease_end: string | null;
  status: string; phone: string | null; email: string | null; login: Login }
interface Member { id: string; user_id: string | null; full_name: string; relation: string | null; phone: string | null;
  email: string | null; member_type: string; is_active: boolean; login: Login }
interface Occupancy {
  unit: { id: string; unit_number: string; tower_name: string | null; status: string };
  owners: Owner[]; tenancies: Tenancy[]; household: { id: string; members: Member[] } | null;
}
interface Invite { name: string; link: string; phone: string | null }
type Kind = "owner" | "tenant" | "member";

/** Numbers are stored the way people type them at sign-in: no spaces, and a bare 10-digit number is Indian. */
export function cleanPhone(v: string): string | null {
  const s = v.replace(/[\s-]/g, "");
  if (!s) return null;
  return /^\d{10}$/.test(s) ? `+91${s}` : s;
}

/** The server builds links from its configured address; point them at the address this page is served from. */
const shareable = (link: string) => {
  const token = new URL(link, window.location.origin).searchParams.get("token");
  return token ? `${window.location.origin}/accept-invite?token=${encodeURIComponent(token)}` : link;
};

function LoginBadge({ login }: { login: Login }) {
  if (login === "active") return <Badge tone="green">Signed up</Badge>;
  if (login === "invited") return <Badge tone="amber">Link sent</Badge>;
  if (login === "invite_expired") return <Badge tone="red">Link expired</Badge>;
  return null;
}

function InviteBox({ invite, onClose }: { invite: Invite; onClose: () => void }) {
  const { meta } = useAuth();
  const [copied, setCopied] = useState(false);
  const link = shareable(invite.link);
  const first = invite.name.split(" ")[0];
  const text = `Hello ${first}, ${meta?.company?.name ?? "the management office"} has set up your resident account. ` +
    `Set your password here (the link works for 7 days): ${link}`;
  const wa = invite.phone ? `https://wa.me/${invite.phone.replace(/\D/g, "")}?text=${encodeURIComponent(text)}` : null;
  const copy = async () => {
    try { await navigator.clipboard.writeText(link); setCopied(true); } catch { setCopied(false); }
  };
  return (
    <div className="space-y-2 rounded-[18px] bg-lime-50 p-4 ring-1 ring-lime-200" role="status">
      <p className="text-sm font-medium text-ink">Share this sign-in link with {invite.name}</p>
      <p className="text-xs text-soft">They open it, choose a password, then sign in with their phone or email. It works for
        7 days; you can send a new one from here later.</p>
      <Input readOnly aria-label="Sign-in link" value={link} onFocus={(e) => e.currentTarget.select()} />
      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={copy}>{copied ? "Copied" : "Copy link"}</Button>
        {wa && <a href={wa} target="_blank" rel="noreferrer"
          className="inline-flex items-center rounded-full bg-white px-3 py-1.5 font-label text-[13px] font-medium ring-1 ring-black/10 hover:bg-cell">
          Send on WhatsApp</a>}
        <Button size="sm" variant="ghost" onClick={onClose}>Done</Button>
      </div>
    </div>
  );
}

const BLANK = { full_name: "", phone: "", email: "", relation: "", resides: true, can_sign_in: true,
  from_date: todayISO(), lease_start: todayISO(), lease_end: "" };

function PersonForm({ kind, unitId, householdId, hasOwner, tenanted, onSaved, onCancel }: {
  kind: Kind; unitId: string; householdId: string | null; hasOwner: boolean; tenanted: boolean;
  onSaved: (invite: Invite | null) => void; onCancel: () => void }) {
  const act = useAct();
  const [f, setF] = useState(BLANK);
  const phone = cleanPhone(f.phone);
  const email = f.email.trim() || null;
  const needsContact = kind !== "member" || f.can_sign_in;
  const ok = f.full_name.trim().length >= 2 && (!needsContact || phone || email);
  const save = () => act.run(async () => {
    const who = { full_name: f.full_name.trim(), phone, email };
    let r: { invite_link?: string | null };
    if (kind === "owner") r = await post(`/units/${unitId}/ownerships`, { ...who, resides: f.resides, from_date: f.from_date });
    else if (kind === "tenant") r = await post("/tenancies", { ...who, unit_id: unitId, lease_start: f.lease_start,
      lease_end: f.lease_end || null });
    else r = await post(`/households/${householdId}/members`, { ...who, relation: f.relation.trim() || null,
      create_login: f.can_sign_in });
    onSaved(r.invite_link ? { name: who.full_name, link: r.invite_link, phone } : null);
  }, kind === "tenant" && hasOwner ? "Tenant added. The owner has been asked to approve." : "Added");
  const title = { owner: "Add an owner", tenant: "Add a tenant", member: "Add a family member" }[kind];
  return (
    <div className="space-y-3 rounded-[18px] bg-canvas p-4">
      <p className="font-label text-[14px] font-semibold">{title}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Full name"><Input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
        {kind === "member" && <Field label="Relation (optional)">
          <Input placeholder="e.g. Spouse, Son, Mother" value={f.relation} onChange={(e) => setF({ ...f, relation: e.target.value })} /></Field>}
        <Field label="Mobile number" hint="10 digits, or with country code (+91…)">
          <Input type="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
        <Field label="Email (optional)"><Input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
        {kind === "owner" && <Field label="Owner since"><Input type="date" value={f.from_date} onChange={(e) => setF({ ...f, from_date: e.target.value })} /></Field>}
        {kind === "tenant" && <>
          <Field label="Lease starts"><Input type="date" value={f.lease_start} onChange={(e) => setF({ ...f, lease_start: e.target.value })} /></Field>
          <Field label="Lease ends (optional)"><Input type="date" value={f.lease_end} onChange={(e) => setF({ ...f, lease_end: e.target.value })} /></Field>
        </>}
      </div>
      {kind === "owner" && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.resides && !tenanted} disabled={tenanted}
            onChange={(e) => setF({ ...f, resides: e.target.checked })} />
          Lives in this flat{tenanted && " (not while it is rented out)"}</label>
      )}
      {kind === "member" && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.can_sign_in} onChange={(e) => setF({ ...f, can_sign_in: e.target.checked })} />
          Can sign in to the app (needs a mobile number or email)</label>
      )}
      {kind === "tenant" && hasOwner && <p className="text-xs text-soft">The owner is asked to approve on their app before
        the tenant's access starts.</p>}
      {needsContact && !phone && !email && f.full_name.trim().length >= 2 &&
        <p className="text-xs text-soft">Add a mobile number or email so they can sign in.</p>}
      <div className="flex gap-2">
        <Button disabled={!ok} loading={act.pending} onClick={save}>Add</Button>
        <Button variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
      <Feedback error={act.error} notice={null} />
    </div>
  );
}

function Person({ name, sub, login, userId, canManage, onInvite, action }: {
  name: string; sub: string; login: Login; userId: string | null; canManage: boolean;
  onInvite: (i: Invite) => void; action?: React.ReactNode }) {
  const act = useAct();
  const resend = () => act.run(async () => {
    const r = await post<{ invite_link: string }>(`/users/${userId}/invite`);
    onInvite({ name, link: r.invite_link, phone: null });
  });
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-2.5">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-ink">{name} <LoginBadge login={login} /></p>
        <p className="text-xs text-soft">{sub}</p>
        {act.error && <p className="text-xs text-rose-700">{act.error}</p>}
      </div>
      {canManage && <div className="flex flex-wrap gap-1">
        {userId && (login === "invited" || login === "invite_expired") &&
          <Button size="sm" variant="secondary" loading={act.pending} onClick={resend}>New sign-in link</Button>}
        {action}
      </div>}
    </li>
  );
}

function Confirm({ label, onConfirm }: { label: string; onConfirm: () => void }) {
  const [sure, setSure] = useState(false);
  return sure
    ? <span className="flex gap-1"><Button size="sm" variant="danger" onClick={onConfirm}>Yes, {label.toLowerCase()}</Button>
      <Button size="sm" variant="ghost" onClick={() => setSure(false)}>Keep</Button></span>
    : <Button size="sm" variant="ghost" onClick={() => setSure(true)}>{label}</Button>;
}

function FlatModal({ unitId, onClose }: { unitId: string; onClose: () => void }) {
  const { can } = useAuth();
  const manage = can("manage_occupancy");
  const occ = useGet<Occupancy>("occupancy", `/units/${unitId}/occupancy`);
  const act = useAct();
  const [adding, setAdding] = useState<Kind | null>(null);
  const [invite, setInvite] = useState<Invite | null>(null);
  const d = occ.data;
  const contact = (p: { phone: string | null; email: string | null }) => [p.phone, p.email].filter(Boolean).join(" · ");
  const owners = d?.owners.filter((o) => !o.to_date) ?? [];
  const tenancy = d?.tenancies.find((t) => ["active", "pending_owner_approval"].includes(t.status));
  const family = d?.household?.members.filter((m) => m.is_active && !["owner", "tenant"].includes(m.member_type)) ?? [];
  const saved = (i: Invite | null) => { setAdding(null); setInvite(i); void occ.refetch(); };
  const run = (fn: () => Promise<unknown>, msg: string) => act.run(async () => { await fn(); await occ.refetch(); }, msg);
  const addButton = (kind: Kind, label: string) => manage && !adding &&
    <Button size="sm" variant="secondary" onClick={() => { setInvite(null); setAdding(kind); }}>{label}</Button>;
  const form = (kind: Kind) => d && adding === kind &&
    <PersonForm kind={kind} unitId={unitId} householdId={d.household?.id ?? null} hasOwner={owners.length > 0}
      tenanted={Boolean(tenancy)} onSaved={saved} onCancel={() => setAdding(null)} />;

  return (
    <Modal open wide onClose={onClose} title={d ? `Flat ${d.unit.unit_number}${d.unit.tower_name ? ` · ${d.unit.tower_name}` : ""}` : "Flat"}>
      {!d ? <Spinner /> : (
        <div className="space-y-5">
          {invite && <InviteBox invite={invite} onClose={() => setInvite(null)} />}
          <Feedback error={act.error} notice={act.notice} />
          <section>
            <div className="flex items-center justify-between gap-2"><h3 className="font-label text-[14px] font-semibold">Owners</h3>
              {addButton("owner", "Add owner")}</div>
            {owners.length === 0 && <p className="py-2 text-sm text-soft">No owner recorded.</p>}
            <ul className="divide-y divide-black/5">{owners.map((o) => (
              <Person key={o.id} name={o.full_name} login={o.login} userId={o.user_id} canManage={manage} onInvite={setInvite}
                sub={[o.resides ? "Lives here" : "Does not live here", `since ${fmtDate(o.from_date)}`, contact(o)].filter(Boolean).join(" · ")}
                action={<Confirm label="End ownership" onConfirm={() => run(() => post(`/ownerships/${o.id}/end`, {}), `${o.full_name} is no longer an owner`)} />} />
            ))}</ul>
            {form("owner")}
          </section>
          <section>
            <div className="flex items-center justify-between gap-2"><h3 className="font-label text-[14px] font-semibold">Tenant</h3>
              {!tenancy && addButton("tenant", "Add tenant")}</div>
            {!tenancy && !adding && <p className="py-2 text-sm text-soft">Not rented out.</p>}
            {tenancy && <ul><Person name={tenancy.tenant_name} login={tenancy.login} userId={tenancy.tenant_user_id} canManage={manage}
              onInvite={setInvite}
              sub={[tenancy.status === "pending_owner_approval" ? "Waiting for the owner's approval" : "Active",
                `lease from ${fmtDate(tenancy.lease_start)}${tenancy.lease_end ? ` to ${fmtDate(tenancy.lease_end)}` : ""}`,
                contact(tenancy)].filter(Boolean).join(" · ")}
              action={tenancy.status === "active" && <Confirm label="End tenancy"
                onConfirm={() => run(() => post(`/tenancies/${tenancy.id}/end`, {}), "Tenancy ended")} />} /></ul>}
            {form("tenant")}
          </section>
          <section>
            <div className="flex items-center justify-between gap-2"><h3 className="font-label text-[14px] font-semibold">Family and others living here</h3>
              {d.household && addButton("member", "Add family member")}</div>
            {!d.household && <p className="py-2 text-sm text-soft">Add an owner who lives here, or a tenant, first.</p>}
            {d.household && family.length === 0 && !adding && <p className="py-2 text-sm text-soft">No one else added.</p>}
            <ul className="divide-y divide-black/5">{family.map((m) => (
              <Person key={m.id} name={m.full_name} login={m.login} userId={m.user_id} canManage={manage} onInvite={setInvite}
                sub={[m.relation ? humanize(m.relation) : null, m.user_id ? null : "No sign-in", contact(m)].filter(Boolean).join(" · ")}
                action={<Confirm label="Remove" onConfirm={() => run(() => del(`/household-members/${m.id}`), `${m.full_name} removed`)} />} />
            ))}</ul>
            {form("member")}
          </section>
        </div>
      )}
    </Modal>
  );
}

const STATUS_LABEL: Record<string, string> = { vacant: "Vacant", owner_occupied: "Owner lives here", tenanted: "Rented out" };

export default function Residents() {
  const { projectId } = useAuth();
  const list = useList<FlatRow>("residents", `/projects/${projectId ?? ""}/residents`, undefined, { enabled: Boolean(projectId) });
  const [q, setQ] = useState("");
  const [tower, setTower] = useState("");
  const [show, setShow] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const rows = list.rows;
  const towers = useMemo(() => [...new Set((rows ?? []).map((r) => r.tower_name).filter((t): t is string => Boolean(t)))], [rows]);
  const needle = q.trim().toLowerCase();
  const shown = rows?.filter((r) =>
    (!tower || r.tower_name === tower) &&
    (!show || (show === "pending" ? r.not_signed_in > 0 : show === "empty" ? r.owners.length === 0 : r.status === show)) &&
    (!needle || r.unit_number.toLowerCase().includes(needle) || r.owners.some((o) => o.name.toLowerCase().includes(needle)) ||
      Boolean(r.tenant?.name.toLowerCase().includes(needle))));
  const pending = (rows ?? []).reduce((n, r) => n + r.not_signed_in, 0);
  const noOwner = (rows ?? []).filter((r) => r.owners.length === 0).length;

  return (
    <div className="space-y-5">
      <PageHeader title="Residents"
        subtitle="Add owners, tenants and family to each flat. Everyone you add with a mobile number or email gets a sign-in link to share with them." />
      <div className="grid gap-3 sm:grid-cols-3">
        <Card><div className="px-5 pb-5 pt-4"><p className="text-xs text-soft">Flats</p><p className="font-figure text-[28px]">{rows?.length ?? "–"}</p></div></Card>
        <Card><div className="px-5 pb-5 pt-4"><p className="text-xs text-soft">Flats with no owner recorded</p><p className="font-figure text-[28px]">{rows ? noOwner : "–"}</p></div></Card>
        <Card><div className="px-5 pb-5 pt-4"><p className="text-xs text-soft">People who haven't signed up yet</p><p className="font-figure text-[28px]">{rows ? pending : "–"}</p></div></Card>
      </div>
      <Card>
        <div className="flex flex-wrap gap-2 px-5 pt-5">
          <Input aria-label="Search" placeholder="Search flat or name" className="w-56" value={q} onChange={(e) => setQ(e.target.value)} />
          {towers.length > 1 && <Select aria-label="Tower" className="w-40" value={tower} onChange={(e) => setTower(e.target.value)}
            placeholder="All towers" options={towers.map((t) => ({ value: t, label: t }))} />}
          <Select aria-label="Show" className="w-56" value={show} onChange={(e) => setShow(e.target.value)} placeholder="All flats"
            options={[{ value: "empty", label: "No owner recorded" }, { value: "vacant", label: "Vacant" },
              { value: "owner_occupied", label: "Owner lives here" }, { value: "tenanted", label: "Rented out" },
              { value: "pending", label: "Someone hasn't signed up" }]} />
        </div>
        <div className="px-5 pb-3 pt-2">
          <DataTable rows={shown} empty={rows?.length ? "No flats match." : "No flats in this project yet."} onRow={(r) => setOpen(r.unit_id)}
            columns={[
              { key: "unit_number", label: "Flat", render: (r) => <span className="font-medium">{r.unit_number}
                {r.tower_name && <span className="block text-xs font-normal text-slate-500">{r.tower_name}</span>}</span> },
              { key: "status", label: "Status", render: (r) => <Badge tone={r.status === "vacant" ? "slate" : r.status === "tenanted" ? "violet" : "green"}>
                {STATUS_LABEL[r.status] ?? humanize(r.status)}</Badge> },
              { key: "owners", label: "Owner", render: (r) => r.owners.length ? r.owners.map((o) => o.name).join(", ") : <span className="text-soft">—</span> },
              { key: "tenant", label: "Tenant", render: (r) => r.tenant ? <span>{r.tenant.name}
                {r.tenant.status === "pending_owner_approval" && <span className="block text-xs text-amber-700">Awaiting owner's approval</span>}</span>
                : <span className="text-soft">—</span> },
              { key: "people", label: "People", render: (r) => <span className="font-figure">{r.people}</span> },
              { key: "not_signed_in", label: "Sign-up", render: (r) => r.not_signed_in
                ? <Badge tone="amber">{r.not_signed_in} pending</Badge> : r.people ? <Badge tone="green">All set</Badge> : null },
              { key: "x", label: "", render: (r) => <Button size="sm" variant="secondary" onClick={(e) => { e.stopPropagation(); setOpen(r.unit_id); }}>Open</Button> },
            ]} />
        </div>
      </Card>
      {open && <FlatModal unitId={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
