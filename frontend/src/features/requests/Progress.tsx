/** Where a service request stands, as the server describes it in resident terms (`progress` on the request detail):
 *  the steps with their times, who is attending and when, and a plain history. Shown to residents and tenants, and
 *  to the manager so both see the same thing. Nothing here is computed from costs or internal notes. */
import { Check } from "lucide-react";
import clsx from "clsx";
import { dateTime } from "@/lib/format";

export interface Progress {
  state: string;
  steps: { key: string; label: string; at: string | null; done: boolean; current: boolean }[];
  assignee: { kind: "vendor" | "team"; name: string; visit_at: string | null; work_status: string } | null;
  history: { at: string; text: string; note: string | null }[];
}

const WORK: Record<string, string> = {
  assigned: "Assigned", in_progress: "Working on it now", paused: "Paused", completed: "Work done",
  closed: "Work done", pending_approval: "Awaiting approval", open: "Being arranged",
};

export function RequestProgress({ progress, compact }: { progress: Progress; compact?: boolean }) {
  const { steps, assignee, history, state } = progress;
  return (
    <div className="space-y-4">
      {state === "cancelled" && <p className="rounded-[14px] bg-black/[.05] px-3.5 py-2.5 text-sm text-slate-700">This request was cancelled.</p>}
      {state === "on_hold" && <p className="rounded-[14px] bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">On hold for now. The facility team will pick it up again.</p>}

      {assignee && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[18px] bg-ink px-4 py-3.5 text-white">
          <div className="min-w-0">
            <p className="text-[12px] uppercase tracking-[0.12em] text-white/65">{assignee.kind === "vendor" ? "Service partner" : "Facility team"}</p>
            <p className="font-display text-[17px] font-semibold tracking-[-0.02em]">{assignee.name}</p>
          </div>
          <div className="text-right">
            {assignee.visit_at && !["in_progress", "completed", "closed"].includes(assignee.work_status) ? <>
              <p className="text-[12px] text-white/65">Visit</p>
              <p className="font-figure text-[24px] leading-none">{dateTime(assignee.visit_at)}</p>
            </> : <p className="text-[13px] text-white/80">{WORK[assignee.work_status] ?? ""}</p>}
          </div>
        </div>
      )}

      <ol aria-label="Progress" className="relative space-y-0">
        {steps.map((s, i) => (
          <li key={s.key} className="relative flex gap-3 pb-4 last:pb-0">
            {i < steps.length - 1 && (
              <span aria-hidden className={clsx("absolute left-[11px] top-6 h-[calc(100%-18px)] w-px", s.done ? "bg-ink" : "bg-black/15")} />
            )}
            <span aria-hidden className={clsx("relative z-[1] mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full",
              s.done ? "bg-ink text-white" : s.current ? "bg-acid ring-4 ring-acid/30" : "bg-white ring-1 ring-black/15")}>
              {s.done && <Check className="h-3.5 w-3.5" strokeWidth={2.5} />}
            </span>
            <div className="min-w-0">
              <p className={clsx("text-sm", s.done || s.current ? "font-medium text-ink" : "text-slate-500")}>
                {s.label}{s.current && <span className="sr-only"> (next)</span>}
              </p>
              {s.at ? <p className="text-xs text-slate-500">{dateTime(s.at)}</p>
                : s.current ? <p className="text-xs text-slate-500">Next</p> : null}
            </div>
          </li>
        ))}
      </ol>

      {!compact && history.length > 0 && (
        <details className="group rounded-[18px] bg-white/70 px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium text-ink marker:text-slate-400">Full history ({history.length})</summary>
          <ul className="mt-2 divide-y divide-black/[.06]">
            {[...history].reverse().map((h, i) => (
              <li key={i} className="py-2 text-sm">
                <p className="text-ink">{h.text}</p>
                {h.note && <p className="text-slate-600">{h.note}</p>}
                <p className="text-xs text-slate-500">{dateTime(h.at)}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
