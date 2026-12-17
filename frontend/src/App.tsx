import { Suspense, lazy, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth, type Shell } from "@/lib/auth";
import { Spinner } from "@/components/ui";
import ShellLayout from "@/shells/Shell";
import { SHELL_HOME } from "@/shells/nav";
import Login from "@/pages/Login";

const CommandCenter = lazy(() => import("@/features/ai/CommandCenter"));
const ResidentHome = lazy(() => import("@/pages/resident/Home"));
const ResidentRequests = lazy(() => import("@/pages/resident/Requests"));
const ResidentCommunity = lazy(() => import("@/pages/resident/Community"));
const ResidentServices = lazy(() => import("@/pages/resident/Services"));
const ResidentHousehold = lazy(() => import("@/pages/resident/Household"));
const ResidentConcierge = lazy(() => import("@/pages/resident/Concierge"));
const ResidentBilling = lazy(() => import("@/pages/resident/Billing"));
const ManagerDashboard = lazy(() => import("@/pages/manager/Dashboard"));
const ManagerRequests = lazy(() => import("@/pages/manager/Requests"));
const WorkOrders = lazy(() => import("@/pages/manager/WorkOrders"));
const ManagerCommunity = lazy(() => import("@/pages/manager/Community"));
const DaySheet = lazy(() => import("@/pages/manager/DaySheet"));
const ConciergeQueue = lazy(() => import("@/pages/manager/ConciergeQueue"));
const Collections = lazy(() => import("@/pages/manager/Collections"));
const Approvals = lazy(() => import("@/pages/Approvals"));
const Portfolio = lazy(() => import("@/pages/owner/Portfolio"));
const Team = lazy(() => import("@/pages/manager/Team"));
const Residents = lazy(() => import("@/pages/manager/Residents"));
const AcceptInvite = lazy(() => import("@/pages/AcceptInvite"));
const TechnicianJobs = lazy(() => import("@/pages/staff/TechnicianJobs"));
const Gate = lazy(() => import("@/pages/staff/Gate"));
const GateLog = lazy(() => import("@/pages/staff/GateLog"));
const MockCheckout = lazy(() => import("@/pages/MockCheckout"));

function RequireShell({ shell, children }: { shell: Shell; children: ReactNode }) {
  const { me } = useAuth();
  const loc = useLocation();
  if (!me) return <Navigate to="/login" state={{ from: loc.pathname }} replace />;
  if (!me.shells.includes(shell)) return <Navigate to="/" replace />;
  return <>{children}</>;
}

function Home() {
  const { me, shell } = useAuth();
  if (!me) return <Navigate to="/login" replace />;
  if (!shell) return <div className="p-8 text-center text-sm text-slate-600">Your account has no active role yet. Ask the management office to grant access.</div>;
  return <Navigate to={SHELL_HOME[shell]} replace />;
}

function section(shell: Shell, prefix: string, routes: [string, ReactNode][]) {
  return (
    <Route path={prefix} element={<RequireShell shell={shell}><ShellLayout shell={shell} /></RequireShell>}>
      {routes.map(([path, el]) => path === "" ? <Route key="index" index element={el} /> : <Route key={path} path={path} element={el} />)}
    </Route>
  );
}

export default function App() {
  const { ready, meta } = useAuth();
  if (!ready) return <div className="flex h-full items-center justify-center"><Spinner label="Starting" /></div>;
  if (meta?.setup_required) {
    return <div className="mx-auto max-w-md p-8 text-sm text-slate-700">This installation has not been set up yet. Run the setup step
      described in the README (POST /api/v1/setup/initialize) or load the demo data, then reload.</div>;
  }
  return (
    <Suspense fallback={<Spinner />}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/accept-invite" element={<AcceptInvite />} />
        <Route path="/" element={<Home />} />
        <Route path="/pay/mock/:orderId" element={<MockCheckout />} />
        {section("resident", "/r", [["", <ResidentHome />], ["requests", <ResidentRequests />], ["community", <ResidentCommunity />],
          ["services", <ResidentServices />], ["household", <ResidentHousehold />], ["concierge", <ResidentConcierge />],
          ["billing", <ResidentBilling />], ["ai", <CommandCenter />]])}
        {section("manager", "/m", [["", <ManagerDashboard />], ["requests", <ManagerRequests />], ["work-orders", <WorkOrders />], ["residents", <Residents />], ["team", <Team />],
          ["community", <ManagerCommunity />], ["services", <DaySheet />], ["concierge", <ConciergeQueue />], ["billing", <Collections />],
          ["approvals", <Approvals />], ["ai", <CommandCenter />]])}
        {section("owner", "/o", [["", <Portfolio />], ["approvals", <Approvals />], ["ai", <CommandCenter />]])}
        {section("technician", "/t", [["", <TechnicianJobs />], ["ai", <CommandCenter />]])}
        {section("gate", "/g", [["", <Gate />], ["log", <GateLog />]])}
        {section("desk", "/d", [["", <ConciergeQueue />], ["services", <DaySheet />], ["ai", <CommandCenter />]])}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}
