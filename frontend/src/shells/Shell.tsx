import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Bell, LogOut } from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { get, post, type Page } from "@/lib/api";
import { useAuth, type Shell as ShellKey } from "@/lib/auth";
import { dateTime } from "@/lib/format";
import { Badge, Modal } from "@/components/ui";
import { AiLauncher } from "@/features/ai/Launcher";
import { NAV, SHELL_HOME, SHELL_LABEL } from "./nav";

interface Notification { id: string; title: string; body: string | null; link: string | null; read_at: string | null;
  created_at: string }

function Notifications() {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["notifications"], queryFn: () => get<Page<Notification> & { unread: number }>(
    "/notifications", { page_size: 20 }), refetchInterval: 60_000 });
  const readAll = useMutation({ mutationFn: () => post("/notifications/read-all"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }) });
  const unread = q.data?.unread ?? 0;
  return (
    <>
      <button onClick={() => setOpen(true)} aria-label={`Notifications, ${unread} unread`}
        className="relative rounded-lg p-2 text-slate-600 hover:bg-slate-100">
        <Bell className="h-5 w-5" />
        {unread > 0 && <span className="absolute right-1 top-1 h-2 w-2 rounded-full bg-red-500" />}
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title="Notifications"
        footer={unread > 0 ? <button className="text-sm text-brand" onClick={() => readAll.mutate()}>Mark all read</button> : undefined}>
        {(q.data?.items ?? []).length === 0 && <p className="text-sm text-slate-500">You're all caught up.</p>}
        <ul className="divide-y divide-slate-100">
          {(q.data?.items ?? []).map((n) => (
            <li key={n.id} className="py-2">
              <p className={clsx("text-sm", !n.read_at && "font-semibold")}>{n.title}</p>
              {n.body && <p className="text-sm text-slate-600">{n.body}</p>}
              <p className="text-xs text-slate-400">{dateTime(n.created_at)}</p>
            </li>
          ))}
        </ul>
      </Modal>
    </>
  );
}

function Selectors() {
  const { me, shell, setShell, unitId, setUnitId, projectId, setProjectId } = useAuth();
  const navigate = useNavigate();
  if (!me) return null;
  const sel = "rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm";
  return (
    <div className="flex flex-wrap items-center gap-2">
      {me.shells.length > 1 && (
        <select aria-label="Switch workspace" className={sel} value={shell ?? ""}
          onChange={(e) => { const s = e.target.value as ShellKey; setShell(s); navigate(SHELL_HOME[s]); }}>
          {me.shells.map((s) => <option key={s} value={s}>{SHELL_LABEL[s]}</option>)}
        </select>
      )}
      {shell === "resident" && me.units.length > 1 && (
        <select aria-label="Unit" className={sel} value={unitId ?? ""} onChange={(e) => setUnitId(e.target.value)}>
          {me.units.map((u) => <option key={u.unit_id} value={u.unit_id}>{u.unit_number} · {u.project_name}</option>)}
        </select>
      )}
      {shell !== "resident" && me.projects.length > 1 && (
        <select aria-label="Project" className={sel} value={projectId ?? ""} onChange={(e) => setProjectId(e.target.value || null)}>
          {shell === "owner" || shell === "manager" ? <option value="">All projects</option> : null}
          {me.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      )}
    </div>
  );
}

export default function ShellLayout({ shell }: { shell: ShellKey }) {
  const { me, meta, can, logout } = useAuth();
  const navigate = useNavigate();
  const items = NAV[shell].filter((i) => !i.perm || can(i.perm));
  const mobileItems = items.slice(0, 5);
  const aiPath = items.find((i) => i.to.endsWith("/ai"))?.to;
  const unit = me?.units[0];
  return (
    <div className="flex min-h-full flex-col bg-slate-50">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-2">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand text-sm font-bold text-white">
              {(meta?.company?.name ?? "A").slice(0, 1)}</span>
            <div className="leading-tight">
              <p className="text-sm font-semibold">{meta?.company?.name ?? "Residential platform"}</p>
              <p className="text-xs text-slate-500">{SHELL_LABEL[shell]}{shell === "resident" && unit ? ` · ${unit.project_name}` : ""}</p>
            </div>
          </div>
          {meta?.demo_mode && <Badge tone="amber">DEMO DATA</Badge>}
          {meta?.payment_sandbox && (shell === "resident" || shell === "manager") && <Badge tone="violet">PAYMENTS SANDBOX</Badge>}
          <div className="ml-auto flex items-center gap-2">
            <Selectors />
            <Notifications />
            <span className="hidden text-sm text-slate-600 sm:inline">{me?.full_name}</span>
            <button aria-label="Sign out" className="rounded-lg p-2 text-slate-600 hover:bg-slate-100"
              onClick={async () => { await logout(); navigate("/login"); }}><LogOut className="h-5 w-5" /></button>
          </div>
        </div>
      </header>
      <div className="mx-auto flex w-full max-w-7xl flex-1">
        <nav aria-label="Main" className="hidden w-56 shrink-0 border-r border-slate-200 bg-white p-3 md:block">
          <ul className="space-y-1">
            {items.map((i) => (
              <li key={i.to}>
                <NavLink end={i.to === SHELL_HOME[shell]} to={i.to} className={({ isActive }) => clsx(
                  "flex items-center gap-2 rounded-lg px-3 py-2 text-sm",
                  isActive ? "bg-brand/10 font-medium text-brand" : "text-slate-700 hover:bg-slate-100")}>
                  <i.icon className="h-4 w-4" aria-hidden /> {i.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <main className="min-w-0 flex-1 p-4 pb-24 md:p-6 md:pb-6"><Outlet /></main>
      </div>
      <nav aria-label="Main mobile" className="fixed inset-x-0 bottom-0 z-20 border-t border-slate-200 bg-white md:hidden">
        <ul className="flex">
          {mobileItems.map((i) => (
            <li key={i.to} className="flex-1">
              <NavLink end={i.to === SHELL_HOME[shell]} to={i.to} className={({ isActive }) => clsx(
                "flex flex-col items-center gap-0.5 py-2 text-[11px]", isActive ? "text-brand" : "text-slate-500")}>
                <i.icon className="h-5 w-5" aria-hidden /> {i.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      {aiPath && <AiLauncher fullPath={aiPath} />}
    </div>
  );
}
