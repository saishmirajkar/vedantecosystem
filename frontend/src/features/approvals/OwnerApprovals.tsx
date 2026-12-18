/** "Waiting for your approval" on the resident Home page: requests that name this resident as the approver, such as
 *  a tenant the management office added to a flat they own. Residents have no Approvals page; this is where they
 *  decide, and where approval notifications lead. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { errorMessage, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useList } from "@/lib/data";
import { date as fmtDate } from "@/lib/format";
import { Feedback } from "@/components/Feedback";
import { CardHead, MESH, SIGNAL, SignalCard, StatusPill } from "@/components/ui/signal-matrix-board";

export interface PendingApproval {
  id: string; title: string; action_type: string; status: string; params: Record<string, unknown>; params_hash: string;
  approver_user_id: string | null; requested_by_name: string | null; expires_at: string | null;
}

/** Pending requests addressed to this person by name (not ones they could decide through a staff role). */
export function myPendingApprovals(rows: PendingApproval[] | undefined, userId: string | undefined): PendingApproval[] {
  if (!rows || !userId) return [];
  return rows.filter((a) => a.status === "pending" && a.approver_user_id === userId);
}

/** The body the approve and reject endpoints expect: the hash pins the exact parameters the person saw. */
export function decisionBody(a: PendingApproval, note: string): { note: string | null; params_hash: string } {
  return { note: note.trim() || null, params_hash: a.params_hash };
}

/** One line under the title: who, from when, asked by whom. */
export function approvalSummary(a: PendingApproval): string {
  const p = a.params;
  return [
    typeof p.tenant_name === "string" ? p.tenant_name : null,
    typeof p.lease_start === "string" ? `lease from ${fmtDate(p.lease_start)}` : null,
    a.requested_by_name ? `requested by ${a.requested_by_name}` : null,
  ].filter(Boolean).join(" · ");
}

const pill = "inline-flex items-center justify-center rounded-[8px] px-4 py-2.5 font-label text-[13.5px] font-medium transition-colors disabled:opacity-50";

/** The rows and buttons, without data fetching (rendered on its own in tests). */
export function ApprovalRows({ rows, busy, onDecide }: {
  rows: PendingApproval[]; busy: boolean; onDecide: (a: PendingApproval, approve: boolean, note: string) => void }) {
  const [notes, setNotes] = useState<Record<string, string>>({});
  return (
    <ul className="mt-5 divide-y divide-black/10">
      {rows.map((a) => {
        const note = notes[a.id] ?? "";
        return (
          <li key={a.id} className="flex flex-wrap items-center justify-between gap-3 py-3" data-approval={a.id}>
            <div className="min-w-0">
              <p className="font-display text-[16px] font-semibold">{a.title}</p>
              <p className="font-label text-[13.5px]" style={{ color: SIGNAL.soft }}>{approvalSummary(a)}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input aria-label={`Note for ${a.title}`} placeholder="Note (optional)" value={note}
                onChange={(e) => setNotes({ ...notes, [a.id]: e.target.value })}
                className="w-44 rounded-[8px] bg-white/80 px-3 py-2 font-label text-[13.5px] outline-none ring-1 ring-black/10" />
              <button type="button" className={pill} style={{ background: SIGNAL.ink, color: "#fff" }} disabled={busy}
                onClick={() => onDecide(a, true, note)}>Approve</button>
              <button type="button" className={pill} style={{ background: "rgba(255,255,255,.7)", color: SIGNAL.ink }} disabled={busy}
                onClick={() => onDecide(a, false, note)}>Reject</button>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export function OwnerApprovalsCard() {
  const { me } = useAuth();
  const list = useList<PendingApproval>("approvals-mine", "/approvals", { status: "pending", page_size: 50 },
    { enabled: Boolean(me), refetchInterval: 60_000 });
  const qc = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: async ({ a, approve, note }: { a: PendingApproval; approve: boolean; note: string }) => {
      const r = await post<{ status: string; execution_result: { error?: string } | null }>(
        `/approvals/${a.id}/${approve ? "approve" : "reject"}`, decisionBody(a, note));
      if (r.status === "failed") throw new Error(r.execution_result?.error ?? "The approved action could not be carried out");
    },
    onMutate: () => setNotice(null),
    // Refresh only what a decision changes. A tenant moving in also changes what the owner may see (no household
    // access once they no longer live there), so the signed-in user is reloaded too.
    onSuccess: (_r, { a, approve }) => {
      setNotice(approve
        ? `Approved. ${typeof a.params.tenant_name === "string" ? `${a.params.tenant_name} can now use the app for this flat.` : ""}`.trim()
        : "Rejected. The management office has been told.");
      void qc.invalidateQueries({ queryKey: ["approvals-mine"] });
      void qc.invalidateQueries({ queryKey: ["notifications"] });
      void qc.invalidateQueries({ queryKey: ["me"] });
    },
  });
  const error = m.error ? errorMessage(m.error) : null;
  const rows = myPendingApprovals(list.rows, me?.id);
  // Keep the card while showing the outcome of the last decision, then hide it once nothing is left.
  if (rows.length === 0 && !notice && !error) return null;
  const decide = (a: PendingApproval, approve: boolean, note: string) => m.mutate({ a, approve, note });
  return (
    <SignalCard background={MESH.sand} grain delay={0.04} className="md:col-span-12">
      <CardHead kicker="Approval" title="Waiting for your approval" sub="The management office needs your OK before this goes ahead."
        right={rows.length > 0 ? <StatusPill text={`${rows.length} waiting`} dot /> : undefined} />
      {rows.length > 0 && <ApprovalRows rows={rows} busy={m.isPending} onDecide={decide} />}
      <div className="mt-3 rounded-[14px] bg-white/90 text-ink empty:hidden"><Feedback error={error} notice={notice} /></div>
    </SignalCard>
  );
}
