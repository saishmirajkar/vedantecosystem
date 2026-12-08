import { useState } from "react";
import { Navigate } from "react-router-dom";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Badge, Button, ErrorNote, Field, Input, Tabs } from "@/components/ui";

export default function Login() {
  const { me, meta, login, loginWithToken, shell } = useAuth();
  const [mode, setMode] = useState<"password" | "otp">("password");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (me && shell) return <Navigate to="/" replace />;

  const wrap = (fn: () => Promise<void>) => async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try { await fn(); } catch (x) { setErr(errorMessage(x)); } finally { setBusy(false); }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-slate-50 p-4">
      <div className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-5 text-center">
          <div className="mx-auto mb-2 flex h-12 w-12 items-center justify-center rounded-xl bg-brand text-lg font-bold text-white">
            {(meta?.company?.name ?? "A").slice(0, 1)}</div>
          <h1 className="text-lg font-semibold">{meta?.company?.name ?? "Residential platform"}</h1>
          <p className="text-sm text-slate-500">Sign in to continue</p>
          {meta?.demo_mode && <div className="mt-2"><Badge tone="amber">DEMO DATA</Badge></div>}
        </div>
        <Tabs value={mode} onChange={(m) => { setMode(m); setErr(null); }} tabs={[{ value: "password", label: "Password" }, { value: "otp", label: "Phone code" }]} />
        {mode === "password" ? (
          <form className="space-y-3" onSubmit={wrap(() => login(identifier, password))}>
            <Field label="Email or phone"><Input autoComplete="username" value={identifier} onChange={(e) => setIdentifier(e.target.value)} required /></Field>
            <Field label="Password"><Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></Field>
            <Button type="submit" className="w-full" loading={busy}>Sign in</Button>
          </form>
        ) : (
          <form className="space-y-3" onSubmit={wrap(async () => {
            if (!sent) { await api("/auth/otp/request", { method: "POST", body: { phone } }); setSent(true); return; }
            const r = await api<{ access_token: string }>("/auth/otp/verify", { method: "POST", body: { phone, code } });
            loginWithToken(r.access_token);
          })}>
            <Field label="Registered phone"><Input type="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} required /></Field>
            {sent && <Field label="Code" hint="If the number is registered, a code was sent."><Input inputMode="numeric" value={code} onChange={(e) => setCode(e.target.value)} required /></Field>}
            <Button type="submit" className="w-full" loading={busy}>{sent ? "Verify" : "Send code"}</Button>
          </form>
        )}
        {err && <div className="mt-3"><ErrorNote error={err} /></div>}
      </div>
    </div>
  );
}
