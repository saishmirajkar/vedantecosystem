import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Bell, LogOut } from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { get, post, type Page } from "@/lib/api";
import { useAuth, type Shell as ShellKey } from "@/lib/auth";
import { dateTime } from "@/lib/format";
import { notificationTarget } from "@/lib/links";
import { Badge, Modal } from "@/components/ui";
import { AiLauncher } from "@/features/ai/Launcher";
import { NAV, SHELL_HOME, SHELL_LABEL } from "./nav";

interface Notification { id: string; title: string; body: string | null; link: string | null; read_at: string | null;
  created_at: string }

function Notifications() {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const { shell } = useAuth();
  const navigate = useNavigate();
  const q = useQuery({ queryKey: ["notifications"], queryFn: () => get<Page<Notification> & { unread: number }>(
    "/notifications", { page_size: 20 }), refetchInterval: 60_000 });
  const readAll = useMutation({ mutationFn: () => post("/notifications/read-all"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }) });
  const unread = q.data?.unread ?? 0;
  const go = (n: Notification, to: string) => {
    setOpen(false);
    if (!n.read_at) void post(`/notifications/${n.id}/read`).then(() => qc.invalidateQueries({ queryKey: ["notifications"] }));
    navigate(to);
  };
  return (
    <>
      <button onClick={() => setOpen(true)} aria-label={`Notifications, ${unread} unread`}
        className="relative grid h-10 w-10 place-items-center rounded-full bg-card text-soft hover:bg-white">
        <Bell className="h-[18px] w-[18px]" strokeWidth={1.75} />
        {unread > 0 && <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-acid ring-2 ring-card" />}
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title="Notifications"
        footer={unread > 0 ? <button className="text-sm font-medium text-ink underline underline-offset-4" onClick={() => readAll.mutate()}>Mark all read</button> : undefined}>
        {(q.data?.items ?? []).length === 0 && <p className="text-sm text-slate-500">You're all caught up.</p>}
        <ul className="divide-y divide-black/[.06]">
          {(q.data?.items ?? []).map((n) => {
            const to = notificationTarget(n.link, shell);
            const text = <>
              <p className={clsx("text-sm", !n.read_at && "font-semibold")}>{n.title}</p>
              {n.body && <p className="text-sm text-slate-600">{n.body}</p>}
              <p className="text-xs text-slate-400">{dateTime(n.created_at)}</p>
            </>;
            return (
              <li key={n.id} className="py-2">
                {to ? <button type="button" onClick={() => go(n, to)}
                  className="-mx-2 block w-[calc(100%+1rem)] rounded-[10px] px-2 py-1 text-left hover:bg-cell">{text}</button> : text}
              </li>
            );
          })}
        </ul>
      </Modal>
    </>
  );
}

function Selectors() {
  const { me, shell, setShell, unitId, setUnitId, projectId, setProjectId } = useAuth();
  const navigate = useNavigate();
  if (!me) return null;
  const sel = "h-10 rounded-full border-0 bg-card px-3.5 text-[13px] font-medium text-ink focus:outline-none focus:ring-2 focus:ring-acid/60";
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
  const { pathname } = useLocation();
  const items = NAV[shell].filter((i) => !i.perm || can(i.perm));
  const mobileItems = items.slice(0, 5);
  const aiPath = items.find((i) => i.to.endsWith("/ai"))?.to;
  const unit = me?.units[0];
  return (
    <div className="flex min-h-full flex-col bg-canvas text-ink">
      <header className="sticky top-0 z-20 bg-canvas/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-[88rem] flex-wrap items-center gap-3 px-4 py-3 md:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[11px] bg-ink font-label text-[14px] font-semibold text-white">
              {(meta?.company?.name ?? "A").slice(0, 1)}</span>
            <div className="min-w-0 leading-tight">
              <p className="truncate text-[14px] font-semibold">{meta?.company?.name ?? "Residential platform"}</p>
              <p className="truncate text-[12px] text-slate-500">{SHELL_LABEL[shell]}{shell === "resident" && unit ? ` · ${unit.project_name}` : ""}
                {/* Phones: the badges below are hidden, so the notice moves into this line. */}
                {meta?.demo_mode && <span className="font-medium text-amber-700 sm:hidden"> · Demo data</span>}</p>
            </div>
          </div>
          <div className="hidden flex-wrap gap-1.5 sm:flex">
            {meta?.demo_mode && <Badge tone="amber">Demo data</Badge>}
            {meta?.payment_sandbox && (shell === "resident" || shell === "manager") && <Badge tone="violet">Payments sandbox</Badge>}
          </div>
          <div className="ml-auto flex items-center gap-2">
            <Selectors />
            <Notifications />
            <span className="hidden items-center gap-2 rounded-full bg-card py-1 pl-1 pr-3.5 text-[13px] font-medium sm:flex">
              <span aria-hidden className="grid h-8 w-8 place-items-center rounded-full bg-white text-[12px] font-semibold text-soft">
                {(me?.full_name ?? "?").slice(0, 1)}</span>
              {me?.full_name}
            </span>
            <button aria-label="Sign out" title="Sign out" className="grid h-10 w-10 place-items-center rounded-full bg-card text-soft hover:bg-white"
              onClick={async () => { await logout(); navigate("/login"); }}><LogOut className="h-[18px] w-[18px]" strokeWidth={1.75} /></button>
          </div>
        </div>
      </header>
      <div className="mx-auto flex w-full max-w-[88rem] flex-1 gap-2 md:px-2">
        <nav aria-label="Main" className="hidden w-60 shrink-0 p-3 pt-4 md:block">
          <ul className="sticky top-20 space-y-1">
            {items.map((i) => (
              <li key={i.to}>
                <NavLink end={i.to === SHELL_HOME[shell]} to={i.to} className={({ isActive }) => clsx(
                  "flex items-center gap-3 rounded-full px-4 py-2.5 text-[14px] transition-colors",
                  isActive ? "bg-ink font-medium text-white" : "text-slate-600 hover:bg-card hover:text-ink")}>
                  <i.icon className="h-[17px] w-[17px]" strokeWidth={1.75} aria-hidden /> {i.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <main className="min-w-0 flex-1 px-4 pb-28 pt-3 md:px-5 md:pb-10 md:pt-4"><Outlet /></main>
      </div>
      <nav aria-label="Main mobile" className="fixed inset-x-3 bottom-3 z-20 rounded-[22px] bg-ink/95 p-1.5 shadow-xl backdrop-blur md:hidden">
        <ul className="flex">
          {mobileItems.map((i) => (
            <li key={i.to} className="min-w-0 flex-1">
              <NavLink end={i.to === SHELL_HOME[shell]} to={i.to} className={({ isActive }) => clsx(
                "flex flex-col items-center gap-0.5 rounded-[16px] py-2 text-[11px]",
                isActive ? "bg-white/15 text-white" : "text-white/65")}>
                <i.icon className="h-5 w-5" strokeWidth={1.75} aria-hidden /> <span className="max-w-full truncate px-1">{i.label}</span>
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      {/* Not on the Command Center itself: the page is the assistant, and the button would cover its Send. */}
      {aiPath && pathname !== aiPath && <AiLauncher fullPath={aiPath} />}
    </div>
  );
}
