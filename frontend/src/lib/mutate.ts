import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { errorMessage } from "./api";

/** Run a write, refresh every cached list on success, keep the last error/notice for display. */
export function useAct() {
  const qc = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: async ({ run }: { run: () => Promise<unknown>; done?: string }) => run(),
    onSuccess: (_r, v) => { setNotice(v.done ?? null); void qc.invalidateQueries(); },
    onMutate: () => setNotice(null),
  });
  return {
    run: (run: () => Promise<unknown>, done?: string) => m.mutateAsync({ run, done }).catch(() => undefined),
    pending: m.isPending,
    error: m.error ? errorMessage(m.error) : null,
    notice,
    reset: () => { m.reset(); setNotice(null); },
  };
}
