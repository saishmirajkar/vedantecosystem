import { Bot, Maximize2, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ChatPanel } from "./Chat";

/** Floating assistant available on every screen of the shell. */
export function AiLauncher({ fullPath }: { fullPath: string }) {
  const [open, setOpen] = useState(false);
  const [conv, setConv] = useState<string | null>(null);
  return (
    <>
      {!open && (
        <button onClick={() => setOpen(true)} aria-label="Open AI assistant"
          className="fixed bottom-24 right-4 z-30 flex h-14 w-14 items-center justify-center rounded-full bg-ink text-white shadow-xl ring-4 ring-canvas hover:bg-brand-dark md:bottom-6 md:right-6">
          <Bot className="h-6 w-6" strokeWidth={1.75} />
          <span aria-hidden className="absolute right-3 top-3 h-2 w-2 rounded-full bg-acid" />
        </button>
      )}
      {open && (
        <div role="dialog" aria-label="AI assistant"
          className="fixed inset-x-0 bottom-0 z-40 flex h-[80vh] flex-col overflow-hidden rounded-t-[28px] bg-card shadow-2xl ring-1 ring-black/5 md:inset-x-auto md:bottom-6 md:right-6 md:h-[38rem] md:w-[27rem] md:rounded-[28px]">
          <div className="flex items-center justify-between px-4 py-3">
            <span className="flex items-center gap-2.5 font-display text-[15px] font-semibold tracking-[-0.02em]">
              <span className="grid h-8 w-8 place-items-center rounded-full bg-ink text-white"><Bot className="h-4 w-4" strokeWidth={1.75} /></span>
              AI assistant</span>
            <div className="flex gap-1">
              <Link to={fullPath} onClick={() => setOpen(false)} aria-label="Open full Command Center"
                className="grid h-9 w-9 place-items-center rounded-full bg-white/80 hover:bg-white"><Maximize2 className="h-4 w-4" /></Link>
              <button onClick={() => setOpen(false)} aria-label="Close" className="grid h-9 w-9 place-items-center rounded-full bg-white/80 hover:bg-white"><X className="h-4 w-4" /></button>
            </div>
          </div>
          <div className="min-h-0 flex-1"><ChatPanel compact conversationId={conv} onConversation={setConv} /></div>
        </div>
      )}
    </>
  );
}
