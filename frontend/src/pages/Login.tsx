import { useState } from "react";
import { Navigate } from "react-router-dom";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Badge, Button, ErrorNote, Field, Input, Tabs } from "@/components/ui";
import { GRAIN, MESH } from "@/components/ui/signal-theme";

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

  const company = meta?.company?.name ?? "Residential platform";
  return (
    <div className="flex min-h-full items-center justify-center bg-canvas p-3 sm:p-6">
      <div className="grid w-full max-w-5xl gap-3 md:grid-cols-[1.1fr_1fr]">
        <section className="relative isolate flex min-h-[220px] flex-col overflow-hidden rounded-[30px] p-6 text-white md:min-h-[560px] md:rounded-[38px] md:p-7"
          style={{ background: MESH.cool }}>
          <span aria-hidden className="pointer-events-none absolute inset-0 -z-10"
            style={{ backgroundImage: GRAIN, backgroundSize: "90px 90px", mixBlendMode: "soft-light", opacity: 0.5 }} />
          <div className="flex items-center gap-2.5">
            <span className="grid h-8 w-8 place-items-center rounded-[10px] bg-white/25 font-label text-[13px] font-semibold">
              {company.slice(0, 1)}</span>
            <span className="font-label text-[14px] font-semibold">{company}</span>
          </div>
          <div className="mt-auto pt-10">
            <p className="max-w-[14ch] font-display text-[34px] font-medium leading-[0.95] tracking-[-0.05em] sm:text-[48px]">
              Your residence, in one place.</p>
            <p className="mt-4 max-w-[40ch] font-label text-[14px] leading-[1.55] text-white/85">
              Requests, dues, visitors, services and the building's news, together with an assistant that drafts
              actions for you to confirm.</p>
          </div>
        </section>
        <div className="flex flex-col justify-center rounded-[30px] bg-card p-6 sm:p-9 md:rounded-[38px]">
          <div className="mb-6">
            <h1 className="font-display text-[30px] font-medium leading-none tracking-[-0.045em]">Sign in</h1>
            <p className="mt-2 text-[14px] text-soft">Welcome back. Use your email or phone.</p>
            {meta?.demo_mode && <div className="mt-3"><Badge tone="amber">Demo data</Badge></div>}
          </div>
        <Tabs value={mode} onChange={(m) => { setMode(m); setErr(null); }} tabs={[{ value: "password", label: "Password" }, { value: "otp", label: "Phone code" }]} />
        {mode === "password" ? (
          <form className="space-y-4" onSubmit={wrap(() => login(identifier, password))}>
            <Field label="Email or phone"><Input autoComplete="username" value={identifier} onChange={(e) => setIdentifier(e.target.value)} required /></Field>
            <Field label="Password"><Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></Field>
            <Button type="submit" className="w-full" loading={busy}>Sign in</Button>
          </form>
        ) : (
          <form className="space-y-4" onSubmit={wrap(async () => {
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
    </div>
  );
}
