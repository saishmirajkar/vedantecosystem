import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, get, onTokenChange, refreshAccessToken, setAccessToken } from "./api";
import { setLocale } from "./format";

export type Shell = "owner" | "manager" | "resident" | "technician" | "gate" | "desk";

export interface MeUnit {
  unit_id: string;
  unit_number: string;
  project_id: string;
  project_name: string;
  tower_name: string | null;
  relationship: string;
}

export interface Me {
  id: string;
  full_name: string;
  email: string | null;
  phone: string | null;
  shells: Shell[];
  permissions: string[];
  grants: { role_key: string; role_name: string; shell: string; scope_type: string; project_id: string | null }[];
  units: MeUnit[];
  projects: { id: string; name: string; code?: string }[];
}

export interface Meta {
  setup_required: boolean;
  company: { name: string; brand_primary?: string; currency: string; locale: string; timezone: string } | null;
  demo_mode: boolean;
  payment_sandbox: boolean;
  ai_provider: string;
  environment: string;
}

export interface AuthState {
  ready: boolean;
  me: Me | null;
  meta: Meta | undefined;
  shell: Shell | null;
  setShell: (s: Shell) => void;
  unitId: string | null;
  setUnitId: (id: string | null) => void;
  projectId: string | null;
  setProjectId: (id: string | null) => void;
  can: (perm: string) => boolean;
  login: (identifier: string, password: string) => Promise<void>;
  loginWithToken: (token: string) => void;
  logout: () => Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);
/** Exposed so component tests can render with a fixed signed-in user. */
export const AuthContext = Ctx;

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [token, setToken] = useState<string | null>(null);
  const [booted, setBooted] = useState(false);
  const [shell, setShellState] = useState<Shell | null>(() => localStorage.getItem("above.shell") as Shell | null);
  const [unitId, setUnitIdState] = useState<string | null>(() => localStorage.getItem("above.unit"));
  const [projectId, setProjectIdState] = useState<string | null>(() => localStorage.getItem("above.project"));

  useEffect(() => onTokenChange(setToken), []);
  useEffect(() => {
    refreshAccessToken().finally(() => setBooted(true));
  }, []);

  const meta = useQuery({ queryKey: ["meta"], queryFn: () => get<Meta>("/meta"), staleTime: 300_000 });
  useEffect(() => {
    if (meta.data?.company) setLocale(meta.data.company);
  }, [meta.data]);

  const me = useQuery({ queryKey: ["me", token ? "auth" : "anon"], queryFn: () => get<Me>("/auth/me"),
    enabled: !!token, staleTime: 60_000 });

  const value = useMemo<AuthState>(() => {
    const m = me.data ?? null;
    const shells = m?.shells ?? [];
    const activeShell = shell && shells.includes(shell) ? shell : (shells[0] ?? null);
    const units = m?.units ?? [];
    const activeUnit = unitId && units.some((u) => u.unit_id === unitId) ? unitId : (units[0]?.unit_id ?? null);
    const projects = m?.projects ?? [];
    const activeProject = projectId && projects.some((p) => p.id === projectId) ? projectId :
      (units.find((u) => u.unit_id === activeUnit)?.project_id ?? (projects.length === 1 ? projects[0]!.id : null));
    const perms = new Set(m?.permissions ?? []);
    return {
      ready: booted && (!token || !me.isLoading),
      me: m,
      meta: meta.data,
      shell: activeShell,
      setShell: (s) => { localStorage.setItem("above.shell", s); setShellState(s); },
      unitId: activeUnit,
      setUnitId: (id) => { if (id) localStorage.setItem("above.unit", id); else localStorage.removeItem("above.unit"); setUnitIdState(id); },
      projectId: activeProject,
      setProjectId: (id) => { if (id) localStorage.setItem("above.project", id); else localStorage.removeItem("above.project"); setProjectIdState(id); },
      can: (perm) => perms.has(perm),
      login: async (identifier, password) => {
        const r = await api<{ access_token: string }>("/auth/login", { method: "POST", body: { identifier, password } });
        setAccessToken(r.access_token);
      },
      loginWithToken: (t) => setAccessToken(t),
      logout: async () => {
        try { await api("/auth/logout", { method: "POST", body: {} }); } catch { /* already signed out */ }
        setAccessToken(null);
        qc.clear();
      },
    };
  }, [me.data, me.isLoading, meta.data, shell, unitId, projectId, booted, token, qc]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}

export function useCan() {
  const { can } = useAuth();
  return useCallback((p: string) => can(p), [can]);
}
