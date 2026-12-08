import { ErrorNote } from "./ui";

export function Feedback({ error, notice }: { error: string | null; notice: string | null }) {
  if (error) return <ErrorNote error={error} />;
  if (notice) return <p role="status" className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700">{notice}</p>;
  return null;
}
