import { ErrorNote } from "./ui";

export function Feedback({ error, notice }: { error: string | null; notice: string | null }) {
  if (error) return <ErrorNote error={error} />;
  if (notice) return <p role="status" className="rounded-[14px] bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800">{notice}</p>;
  return null;
}
