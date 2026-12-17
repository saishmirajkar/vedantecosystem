/** Where a sign-in link lands: a new resident (or staff member) sets their password, then signs in. */
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Button, ErrorNote, Field, Input } from "@/components/ui";

export default function AcceptInvite() {
  const { meta } = useAuth();
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const company = meta?.company?.name ?? "Residential platform";
  const mismatch = again.length > 0 && again !== password;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      await api("/auth/invitations/accept", { method: "POST", body: { token, password } });
      setDone(true);
    } catch (x) { setErr(errorMessage(x)); } finally { setBusy(false); }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-canvas p-3 sm:p-6">
      <div className="w-full max-w-md rounded-[30px] bg-card p-6 sm:p-9">
        <p className="font-label text-[13px] font-semibold text-soft">{company}</p>
        {done ? (
          <>
            <h1 className="mt-2 font-display text-[30px] font-medium leading-none tracking-[-0.045em]">You're all set</h1>
            <p className="mt-3 text-[14px] text-soft">Your password is saved. Sign in with the phone number or email the
              management office has for you.</p>
            <Link to="/login" className="mt-6 inline-flex w-full items-center justify-center rounded-full bg-ink px-4 py-2.5 font-label text-[14px] font-medium text-white">
              Go to sign in</Link>
          </>
        ) : !token ? (
          <>
            <h1 className="mt-2 font-display text-[30px] font-medium leading-none tracking-[-0.045em]">Link incomplete</h1>
            <p className="mt-3 text-[14px] text-soft">Open the full link you were sent, or ask the management office to
              send it again.</p>
          </>
        ) : (
          <form className="mt-2 space-y-4" onSubmit={submit}>
            <div>
              <h1 className="font-display text-[30px] font-medium leading-none tracking-[-0.045em]">Set your password</h1>
              <p className="mt-2 text-[14px] text-soft">Choose a password to finish setting up your account.</p>
            </div>
            <Field label="New password" hint="At least 10 characters.">
              <Input type="password" autoComplete="new-password" minLength={10} value={password}
                onChange={(e) => setPassword(e.target.value)} required /></Field>
            <Field label="Type it again">
              <Input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required /></Field>
            {mismatch && <p className="text-sm text-rose-700">The two passwords don't match.</p>}
            <Button type="submit" className="w-full" loading={busy} disabled={password.length < 10 || again !== password}>
              Save password</Button>
            {err && <ErrorNote error={err} />}
          </form>
        )}
      </div>
    </div>
  );
}
