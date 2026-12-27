/** Small design system (shadcn-style: plain components in the repo, Tailwind classes, no UI kit).
 *  Styled in the signal theme (see index.css): soft cards on a light ground, pill controls, ink for
 *  emphasis, Instrument Serif for headline figures. */
import { cn as clsx } from "@/lib/utils";
import { Loader2, X } from "lucide-react";
import { useEffect, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode,
  type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { cell, humanize } from "@/lib/format";

type Variant = "primary" | "secondary" | "ghost" | "danger";

export function Button({ variant = "primary", size = "md", loading, className, children, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md"; loading?: boolean }) {
  return (
    <button
      {...rest}
      disabled={rest.disabled || loading}
      className={clsx(
        "inline-flex items-center justify-center gap-2 rounded-full font-label font-medium transition-colors",
        "disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink",
        size === "sm" ? "px-3.5 py-1.5 text-[13px]" : "px-5 py-2.5 text-[14px]",
        variant === "primary" && "bg-ink text-white hover:bg-brand-dark",
        variant === "secondary" && "bg-white text-ink ring-1 ring-black/10 ring-inset hover:bg-cell",
        variant === "ghost" && "text-slate-700 hover:bg-black/5",
        variant === "danger" && "bg-red-600 text-white hover:bg-red-700",
        className,
      )}
    >
      {loading && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

export function Card({ title, actions, children, className }:
  { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={clsx("min-w-0 rounded-[24px] bg-card md:rounded-[28px]", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-center justify-between gap-2 px-5 pt-5">
          <h2 className="font-display text-[17px] font-semibold tracking-[-0.02em] text-ink">{title}</h2>
          <div className="flex flex-wrap gap-2">{actions}</div>
        </header>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

const TONES: Record<string, string> = {
  green: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  red: "bg-red-50 text-red-700 ring-red-200",
  blue: "bg-sky-50 text-sky-700 ring-sky-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
  slate: "bg-black/[.05] text-slate-700 ring-black/5",
};

export function Badge({ tone = "slate", children }: { tone?: keyof typeof TONES | string; children: ReactNode }) {
  return <span className={clsx("inline-flex items-center whitespace-nowrap rounded-full px-2.5 py-0.5 font-label text-[12px] font-medium ring-1 ring-inset",
    TONES[tone] ?? TONES.slate)}>{children}</span>;
}

const STATUS_TONE: Record<string, string> = {
  open: "amber", submitted: "amber", pending: "amber", pending_approval: "violet", placed: "amber", quoted: "violet",
  acknowledged: "blue", assigned: "blue", scheduled: "blue", in_progress: "blue", accepted: "blue",
  out_for_delivery: "blue", confirmed: "green", resolved: "green", closed: "slate", completed: "green",
  delivered: "green", fulfilled: "green", executed: "green", paid: "green", active: "green", published: "green",
  succeeded: "green", cancelled: "slate", rejected: "red", failed: "red", declined: "red", expired: "slate",
  overdue: "red", partially_paid: "amber", issued: "amber", suspended: "amber", revoked: "red", paused: "amber",
  awaiting_approval: "violet", applied: "green", approved: "green", blocked: "red", overridden: "slate", held: "amber",
  received: "amber", awarded: "green", consulting: "violet", escalated: "red", responded: "blue", reported: "amber",
  notified: "blue", loss_adjuster: "blue", settled: "green", renewing: "amber", renewed: "slate", withdrawn: "slate",
  superseded: "slate", proposed: "amber", draft: "slate", repairs: "blue",
};

export function StatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <span className="text-slate-400">—</span>;
  return <Badge tone={STATUS_TONE[status] ?? "slate"}>{humanize(status)}</Badge>;
}

const LABEL_TONE: Record<string, string> = {
  verified: "green", calculated: "blue", recommendation: "violet", draft: "amber", completed: "green",
};

/** Every AI card carries one of these labels (docs/AGENT_ARCHITECTURE.md §7). */
export function AiLabel({ label }: { label: string }) {
  return <Badge tone={LABEL_TONE[label] ?? "slate"}>{humanize(label)}</Badge>;
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block text-sm">
      <span className="mb-1.5 block font-label text-[13px] font-medium text-slate-700">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

const inputCls = "w-full rounded-[14px] border border-black/10 bg-cell px-3.5 py-2.5 text-sm text-ink placeholder:text-slate-400 " +
  "focus:border-ink focus:outline-none focus:ring-2 focus:ring-acid/60 disabled:bg-slate-100 disabled:text-slate-500";

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={clsx(inputCls, props.className)} />;
}

export function Textarea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea rows={3} {...props} className={clsx(inputCls, props.className)} />;
}

export function Select({ options, placeholder, ...props }: SelectHTMLAttributes<HTMLSelectElement> & {
  options: { value: string; label: string }[]; placeholder?: string }) {
  return (
    <select {...props} className={clsx(inputCls, props.className)}>
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-6 text-sm text-slate-500" role="status">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {label}…
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-sm text-slate-500">{children}</p>;
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = error instanceof Error ? error.message : String(error);
  return <p role="alert" className="rounded-[14px] bg-red-50 px-3.5 py-2.5 text-sm text-red-700">{msg}</p>;
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-x-6 gap-y-4 pt-1">
      <div className="min-w-0">
        <h1 className="font-display text-[30px] font-medium leading-[1] tracking-[-0.045em] text-ink sm:text-[38px]">{title}</h1>
        {subtitle && <p className="mt-3 max-w-[60ch] text-[14px] leading-[1.55] text-soft">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function Stat({ label, value, tone, hint }: { label: string; value: ReactNode; tone?: "red" | "green" | "amber";
  hint?: string }) {
  return (
    <div className="flex min-w-0 flex-col justify-between gap-5 rounded-[24px] bg-cell p-4 md:rounded-[28px] md:p-5">
      <p className="text-[13px] text-slate-500">{label}</p>
      <div>
        <p className={clsx("font-figure text-[40px] leading-[0.9] tracking-[-0.01em] [overflow-wrap:anywhere]",
          tone === "red" && "text-red-600", tone === "green" && "text-emerald-700", tone === "amber" && "text-amber-700")}>{value}</p>
        {hint && <p className="mt-2 text-[12px] text-slate-500">{hint}</p>}
      </div>
    </div>
  );
}

export interface Column<T> {
  key: string;
  label: string;
  render?: (row: T) => ReactNode;
  className?: string;
}

export function DataTable<T extends Record<string, unknown>>({ rows, columns, empty = "Nothing here yet.", onRow }:
  { rows: T[] | undefined; columns: Column<T>[]; empty?: string; onRow?: (row: T) => void }) {
  if (!rows) return <Spinner />;
  if (rows.length === 0) return <Empty>{empty}</Empty>;
  return (
    <div className="-mx-5 overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead>
          <tr className="border-b border-black/[.07] text-left text-[11px] uppercase tracking-[0.08em] text-slate-500">
            {columns.map((c) => <th key={c.key} className="px-3.5 py-2.5 font-semibold first:pl-5 last:pr-5">{c.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={String(r.id ?? i)} onClick={onRow ? () => onRow(r) : undefined}
              className={clsx("border-b border-black/[.05] last:border-0", onRow && "cursor-pointer hover:bg-white/70")}>
              {columns.map((c, ci) => (
                <td key={c.key} className={clsx("px-3.5 py-3 align-top first:pl-5 last:pr-5", ci === 0 && "whitespace-nowrap", c.className)}>
                  {c.render ? c.render(r) : c.key === "status" ? <StatusBadge status={r[c.key] as string} /> :
                    cell(c.key, r[c.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Modal({ open, onClose, title, children, footer }:
  { open: boolean; onClose: () => void; title: string; children: ReactNode; footer?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} onCancel={onClose}
      className="m-auto w-[min(32rem,calc(100vw-2rem))] rounded-[28px] bg-card p-0 text-ink shadow-2xl backdrop:bg-ink/35 backdrop:backdrop-blur-[2px]">
      <div className="flex items-center justify-between gap-3 px-6 pb-2 pt-5">
        <h2 className="font-display text-[20px] font-semibold tracking-[-0.03em]">{title}</h2>
        <button aria-label="Close" onClick={onClose} className="grid h-9 w-9 place-items-center rounded-full bg-white/80 hover:bg-white">
          <X className="h-4 w-4" /></button>
      </div>
      <div className="max-h-[70vh] space-y-3 overflow-y-auto px-6 py-3">{children}</div>
      {footer && <div className="flex flex-wrap justify-end gap-2 px-6 pb-5 pt-2">{footer}</div>}
    </dialog>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }:
  { tabs: { value: T; label: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="tablist" className="mb-5 flex w-fit max-w-full gap-1 overflow-x-auto rounded-[14px] bg-card p-1 ring-1 ring-black/5">
      {tabs.map((t) => (
        <button key={t.value} type="button" role="tab" aria-selected={value === t.value} onClick={() => onChange(t.value)}
          className={clsx("shrink-0 whitespace-nowrap rounded-[10px] px-4 py-2 font-label text-[13px] font-medium transition-colors",
            value === t.value ? "bg-ink text-white" : "text-soft hover:text-ink")}>
          {t.label}
        </button>
      ))}
    </div>
  );
}
