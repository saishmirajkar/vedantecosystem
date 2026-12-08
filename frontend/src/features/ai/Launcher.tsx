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
          className="fixed bottom-20 right-4 z-30 flex h-12 w-12 items-center justify-center rounded-full bg-brand text-white shadow-lg hover:bg-brand-dark md:bottom-6">
          <Bot className="h-6 w-6" />
        </button>
      )}
      {open && (
        <div role="dialog" aria-label="AI assistant"
          className="fixed inset-x-0 bottom-0 z-40 flex h-[80vh] flex-col rounded-t-2xl border border-slate-200 bg-white shadow-2xl md:inset-x-auto md:bottom-6 md:right-6 md:h-[36rem] md:w-[26rem] md:rounded-2xl">
          <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2">
            <span className="flex items-center gap-2 text-sm font-semibold"><Bot className="h-4 w-4 text-brand" /> AI assistant</span>
            <div className="flex gap-1">
              <Link to={fullPath} onClick={() => setOpen(false)} aria-label="Open full Command Center"
                className="rounded p-1 hover:bg-slate-100"><Maximize2 className="h-4 w-4" /></Link>
              <button onClick={() => setOpen(false)} aria-label="Close" className="rounded p-1 hover:bg-slate-100"><X className="h-4 w-4" /></button>
            </div>
          </div>
          <div className="min-h-0 flex-1"><ChatPanel compact conversationId={conv} onConversation={setConv} /></div>
        </div>
      )}
    </>
  );
}
