import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageSquarePlus, Trash2 } from "lucide-react";
import { useState } from "react";
import { del, get } from "@/lib/api";
import { dateTime, humanize } from "@/lib/format";
import { Badge, Button, Card, PageHeader } from "@/components/ui";
import { ChatPanel } from "./Chat";
import type { Conversation } from "./types";

interface AgentInfo { key: string; name: string; description: string; status: string; tools: { name: string; kind: string }[] }

export default function CommandCenter() {
  const qc = useQueryClient();
  const [active, setActive] = useState<string | null>(null);
  const convs = useQuery({ queryKey: ["ai-conversations"], queryFn: () => get<Conversation[]>("/ai/conversations") });
  const agents = useQuery({ queryKey: ["ai-agents"],
    queryFn: () => get<{ provider: string; agents: AgentInfo[] }>("/ai/agents"), staleTime: 300_000 });
  const archive = useMutation({
    mutationFn: (id: string) => del(`/ai/conversations/${id}`),
    onSuccess: (_r, id) => { if (id === active) setActive(null); void qc.invalidateQueries({ queryKey: ["ai-conversations"] }); },
  });

  return (
    <div>
      <PageHeader title="AI Command Center"
        subtitle="One assistant that consults each department. It reads your records and drafts actions for you to confirm."
        actions={<Button variant="secondary" onClick={() => setActive(null)}><MessageSquarePlus className="h-4 w-4" /> New chat</Button>} />
      <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
        <aside className="space-y-4">
          <Card title="Conversations">
            <ul className="-mx-2 space-y-1">
              {(convs.data ?? []).map((c) => (
                <li key={c.id} className="group flex items-center gap-1">
                  <button onClick={() => setActive(c.id)}
                    className={`min-w-0 flex-1 rounded px-2 py-1.5 text-left text-sm ${active === c.id ? "bg-slate-100 font-medium" : "hover:bg-slate-50"}`}>
                    <span className="block truncate">{c.title}</span>
                    <span className="block text-xs text-slate-500">{dateTime(c.updated_at)}</span>
                  </button>
                  <button aria-label={`Archive ${c.title}`} onClick={() => archive.mutate(c.id)}
                    className="rounded p-1 text-slate-400 opacity-0 hover:text-red-600 group-hover:opacity-100 focus:opacity-100">
                    <Trash2 className="h-4 w-4" /></button>
                </li>
              ))}
              {convs.data?.length === 0 && <li className="px-2 text-sm text-slate-500">No conversations yet.</li>}
            </ul>
          </Card>
          <Card title="Departments">
            <ul className="space-y-2 text-sm">
              {(agents.data?.agents ?? []).map((a) => (
                <li key={a.key}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{a.name}</span>
                    <Badge tone={a.status === "active" ? "green" : "slate"}>{humanize(a.status)}</Badge>
                  </div>
                  <p className="text-xs text-slate-500">{a.tools.length} tools available to you</p>
                </li>
              ))}
            </ul>
            {agents.data && <p className="mt-3 text-xs text-slate-500">Provider: {humanize(agents.data.provider)}</p>}
          </Card>
        </aside>
        <div className="h-[calc(100vh-12rem)] min-h-[28rem] overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <ChatPanel key={active ?? "new"} conversationId={active} onConversation={setActive} />
        </div>
      </div>
    </div>
  );
}
