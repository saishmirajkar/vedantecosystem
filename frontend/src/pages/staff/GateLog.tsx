import { useAuth } from "@/lib/auth";
import { useList } from "@/lib/data";
import { Card, DataTable, PageHeader } from "@/components/ui";

export default function GateLog() {
  const { me, projectId } = useAuth();
  const pid = projectId ?? me?.projects[0]?.id;
  const q = useList("gate-log", "/gate/entries", { project_id: pid, page_size: 100 }, { enabled: !!pid });
  return (
    <div>
      <PageHeader title="Entry log" subtitle="Recent gate entries. Phone numbers are masked unless your role allows otherwise." />
      <Card>
        <DataTable rows={q.rows} empty="No entries yet." columns={[{ key: "visitor_name", label: "Visitor" }, { key: "visitor_phone", label: "Phone" },
          { key: "unit_number", label: "Unit" }, { key: "entry_type", label: "Type" }, { key: "approval_status", label: "Approval" },
          { key: "entered_at", label: "Entered" }, { key: "exited_at", label: "Exited" }]} />
      </Card>
    </div>
  );
}
