import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, errorMessage, post } from "@/lib/api";
import { cell, dateTime, humanize } from "@/lib/format";
import { AiLabel, Button, ErrorNote, Input, StatusBadge } from "@/components/ui";
import type { Card, DraftCard } from "./types";

function CardFrame({ title, label, link, children }:
  { title: string; label: string; link?: string | null; children: React.ReactNode }) {
  return (
    <div data-ai-card className="rounded-[20px] bg-cell ring-1 ring-black/5">
      <div className="flex items-center justify-between gap-2 px-4 pt-3">
        <span className="font-display text-[14px] font-semibold tracking-[-0.01em] text-ink">{title}</span>
        <AiLabel label={label} />
      </div>
      <div className="px-4 py-3 text-sm">{children}</div>
      {link && <div className="px-4 pb-3 text-right text-xs">
        <Link className="font-medium text-ink underline underline-offset-4 hover:text-soft" to={link}>Open</Link></div>}
    </div>
  );
}

function Fields({ fields }: { fields: Record<string, unknown> }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
      {Object.entries(fields).map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-slate-500">{humanize(k)}</dt>
          <dd className="text-slate-900">{k === "status" ? <StatusBadge status={String(v)} /> : cell(k, v)}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Edits are offered for scalar params only; nested params are shown read-only. */
function editable(v: unknown): v is string | number | boolean | null {
  return v === null || ["string", "number", "boolean"].includes(typeof v);
}

export function DraftView({ card, onChange }: { card: DraftCard; onChange?: (next: DraftCard) => void }) {
  const [draft, setDraft] = useState(card);
  const [editing, setEditing] = useState(false);
  const [params, setParams] = useState<Record<string, unknown>>(card.params);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const apply = (d: DraftCard) => { setDraft(d); setParams(d.params); onChange?.(d); };

  async function act(kind: "confirm" | "cancel") {
    setBusy(kind); setErr(null);
    try {
      const body = kind === "confirm" && editing ? { params } : undefined;
      const r = await post<{ draft: DraftCard }>(`/ai/drafts/${draft.draft_id}/${kind}`, body);
      setEditing(false);
      apply({ ...r.draft, type: "draft" });
    } catch (e) {
      if (e instanceof ApiError && e.body && typeof e.body === "object" && "draft" in e.body) {
        apply({ ...(e.body.draft as DraftCard), type: "draft" });
      }
      setErr(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }

  const pending = draft.status === "pending";
  return (
    <CardFrame title={draft.title} label={draft.status === "executed" ? "completed" : "draft"} link={draft.link}>
      <p className="mb-2 text-slate-700">{draft.summary}</p>
      {!editing && <Fields fields={draft.preview} />}
      {editing && (
        <div className="space-y-2">
          {Object.entries(params).map(([k, v]) => (
            <label key={k} className="block">
              <span className="text-xs text-slate-500">{humanize(k)}</span>
              {editable(v) ? (
                <Input value={v === null ? "" : String(v)}
                  onChange={(e) => setParams({ ...params, [k]: typeof v === "number" ? Number(e.target.value) :
                    typeof v === "boolean" ? e.target.value === "true" : e.target.value })} />
              ) : <p className="text-slate-600">{cell(k, v)}</p>}
            </label>
          ))}
          <p className="text-xs text-slate-500">Changed details create a new draft. You will review it again before anything happens.</p>
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <StatusBadge status={draft.status} />
        {pending && <span className="text-xs text-slate-500">Expires {dateTime(draft.expires_at)}</span>}
      </div>
      {draft.result && draft.status !== "pending" && (
        <div className="mt-2 rounded-[14px] bg-emerald-50 p-3"><Fields fields={draft.result} /></div>
      )}
      {(err || draft.error) && <div className="mt-2"><ErrorNote error={err ?? draft.error} /></div>}
      {pending && (
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" loading={busy === "confirm"} onClick={() => act("confirm")}>
            {editing ? "Save as new draft" : "Confirm"}</Button>
          <Button size="sm" variant="secondary" onClick={() => { setEditing(!editing); setParams(draft.params); }}>
            {editing ? "Stop editing" : "Edit"}</Button>
          <Button size="sm" variant="ghost" loading={busy === "cancel"} onClick={() => act("cancel")}>Cancel</Button>
        </div>
      )}
    </CardFrame>
  );
}

export function AiCard({ card }: { card: Card }) {
  switch (card.type) {
    case "draft":
      return <DraftView card={card} />;
    case "metric":
      return (
        <CardFrame title={card.title} label={card.label} link={card.link}>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {Object.entries(card.metrics).map(([k, v]) => (
              <div key={k} className="rounded-[14px] bg-white p-3">
                <p className="text-xs text-slate-500">{humanize(k)}</p>
                <p className="mt-1 font-figure text-[26px] leading-none [overflow-wrap:anywhere]">{cell(k, v)}</p>
              </div>
            ))}
          </div>
        </CardFrame>
      );
    case "record":
      return <CardFrame title={card.title} label={card.label} link={card.link}><Fields fields={card.fields} /></CardFrame>;
    case "table":
      return (
        <CardFrame title={`${card.title}${card.total > card.rows.length ? ` (${card.rows.length} of ${card.total})` : ""}`}
          label={card.label} link={card.link}>
          {card.rows.length === 0 ? <p className="text-slate-500">{card.empty ?? "Nothing to show."}</p> : (
            <div className="-mx-3 overflow-x-auto">
              <table className="min-w-full text-xs">
                <thead><tr className="text-left text-slate-500">
                  {card.columns.map((c) => <th key={c} className="px-3 py-1 font-medium">{humanize(c)}</th>)}</tr></thead>
                <tbody>
                  {card.rows.map((r, i) => (
                    <tr key={String(r.id ?? i)} className="border-t border-slate-50">
                      {card.columns.map((c) => <td key={c} className="px-3 py-1">
                        {c === "status" ? <StatusBadge status={String(r[c] ?? "")} /> : cell(c, r[c])}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardFrame>
      );
    default:
      return null;
  }
}
