import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Send, User } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { errorMessage, get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Badge, Button, ErrorNote, Spinner } from "@/components/ui";
import { humanize } from "@/lib/format";
import { AiCard } from "./AiCards";
import { RichText } from "@/components/RichText";
import type { ChatOut, Conversation, Message } from "./types";

export function useSuggestions() {
  return useQuery({ queryKey: ["ai-suggestions"], queryFn: () => get<{ agent: string; prompt: string }[]>("/ai/suggestions"),
    staleTime: 300_000 });
}

function Bubble({ m }: { m: Message }) {
  const mine = m.role === "user";
  return (
    <div className={mine ? "flex justify-end gap-2" : "flex gap-2"}>
      {!mine && <span aria-hidden className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-ink text-white"><Bot className="h-4 w-4" strokeWidth={1.75} /></span>}
      <div className={mine ? "max-w-[85%]" : "w-full max-w-[95%] space-y-2"}>
        <div className={mine ? "rounded-[20px] rounded-tr-[6px] bg-ink px-4 py-2.5 text-sm text-white" :
          "rounded-[20px] rounded-tl-[6px] bg-white px-4 py-2.5 text-sm text-ink"}>
          {mine ? m.content : <RichText text={m.content} />}
        </div>
        {!mine && m.agents.length > 0 && (
          <div className="flex flex-wrap gap-1">{m.agents.map((a) => <Badge key={a}>{humanize(a)}</Badge>)}
            {m.status !== "ok" && <Badge tone="amber">{humanize(m.status)}</Badge>}</div>
        )}
        {m.cards.map((c, i) => <AiCard key={`${m.id}-${i}`} card={c} />)}
      </div>
      {mine && <span aria-hidden className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-white text-slate-500"><User className="h-4 w-4" strokeWidth={1.75} /></span>}
    </div>
  );
}

/** One conversation. Pass conversationId to resume; onConversation reports the id the server assigned. */
export function ChatPanel({ conversationId, onConversation, compact }:
  { conversationId: string | null; onConversation?: (id: string) => void; compact?: boolean }) {
  const { unitId, projectId, meta } = useAuth();
  const qc = useQueryClient();
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const suggestions = useSuggestions();

  const conv = useQuery({
    queryKey: ["ai-conversation", conversationId],
    queryFn: () => get<Conversation>(`/ai/conversations/${conversationId}`),
    enabled: !!conversationId,
  });
  useEffect(() => { setMessages(conversationId ? (conv.data?.messages ?? []) : []); }, [conversationId, conv.data]);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [messages]);

  const send = useMutation({
    mutationFn: (message: string) => post<ChatOut>("/ai/chat", {
      message, conversation_id: conversationId, unit_id: unitId, project_id: projectId }),
    onMutate: (message) => {
      setMessages((ms) => [...ms, { id: `local-${Date.now()}`, role: "user", content: message, cards: [], agents: [],
        status: "ok", created_at: new Date().toISOString() }]);
    },
    onSuccess: (r) => {
      setMessages((ms) => [...ms, r.message]);
      if (r.conversation_id !== conversationId) onConversation?.(r.conversation_id);
      void qc.invalidateQueries({ queryKey: ["ai-conversations"] });
    },
  });

  const submit = (m: string) => {
    const v = m.trim();
    if (!v || send.isPending) return;
    setText("");
    send.mutate(v);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3">
        {conv.isLoading && <Spinner />}
        {messages.length === 0 && !conv.isLoading && (
          <div className="space-y-3 py-4">
            <p className="text-sm text-slate-600">Ask about your requests, dues, bookings, deliveries or the building.
              Anything that changes something is prepared as a <strong>draft</strong> for you to confirm.</p>
            {meta?.ai_provider === "offline" && (
              <p className="rounded-[14px] bg-amber-50 px-3 py-2 text-xs text-amber-800">AI provider is offline: answers come straight
                from your records, and actions are not prepared. Use the regular screens to make changes.</p>
            )}
            <div className="flex flex-wrap gap-2">
              {(suggestions.data ?? []).slice(0, compact ? 4 : 8).map((s) => (
                <button key={s.prompt} onClick={() => submit(s.prompt)}
                  className="rounded-full bg-white px-3.5 py-1.5 text-left text-[12.5px] text-slate-700 ring-1 ring-black/5 hover:text-ink hover:ring-black/15">
                  {s.prompt}</button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => <Bubble key={m.id} m={m} />)}
        {send.isPending && <Spinner label="Checking with the departments" />}
        {send.error && <ErrorNote error={errorMessage(send.error)} />}
        <div ref={endRef} />
      </div>
      <form className="flex gap-2 p-3" onSubmit={(e) => { e.preventDefault(); submit(text); }}>
        <label htmlFor="ai-input" className="sr-only">Message</label>
        <input id="ai-input" value={text} onChange={(e) => setText(e.target.value)} maxLength={4000}
          placeholder="Ask the AI Command Center…" autoComplete="off"
          className="min-w-0 flex-1 rounded-full border border-black/10 bg-white px-4 py-2.5 text-sm focus:border-ink focus:outline-none focus:ring-2 focus:ring-acid/60" />
        <Button type="submit" aria-label="Send" loading={send.isPending}><Send className="h-4 w-4" /></Button>
      </form>
    </div>
  );
}
