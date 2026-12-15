import { Camera, X } from "lucide-react";
import { useId, useState } from "react";
import { api, errorMessage } from "@/lib/api";

/** Upload work photos (e.g. the "after" photo an in-unit repair needs). Reports the stored attachment ids. */
export function PhotoInput({ label, unitId, projectId, value, onChange }: {
  label: string;
  unitId?: string | null;
  projectId?: string | null;
  value: string[];
  onChange: (ids: string[]) => void;
}) {
  const id = useId();
  const [names, setNames] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    setBusy(true); setErr(null);
    try {
      const ids = [...value]; const ns = [...names];
      for (const f of Array.from(files).slice(0, 10 - value.length)) {
        const form = new FormData();
        form.set("file", f);
        form.set("purpose", "work_order_photo");
        if (unitId) form.set("unit_id", unitId);
        else if (projectId) form.set("project_id", projectId);
        const a = await api<{ id: string }>("/attachments", { form });
        ids.push(a.id); ns.push(f.name);
      }
      onChange(ids); setNames(ns);
    } catch (x) { setErr(errorMessage(x)); } finally { setBusy(false); }
  };
  return (
    <div className="text-sm">
      <span className="mb-1.5 block font-label text-[13px] font-medium text-slate-700">{label}</span>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={id} className="inline-flex cursor-pointer items-center gap-2 rounded-full bg-white px-3.5 py-1.5 text-[13px] font-medium ring-1 ring-black/10 hover:bg-cell">
          <Camera className="h-4 w-4" strokeWidth={1.75} /> {busy ? "Uploading…" : "Add photo"}
        </label>
        <input id={id} type="file" accept="image/*" capture="environment" multiple className="sr-only" disabled={busy}
          onChange={(e) => { void upload(e.target.files); e.target.value = ""; }} />
        {names.map((n, i) => (
          <span key={value[i]} className="inline-flex items-center gap-1 rounded-full bg-black/[.05] py-1 pl-3 pr-1 text-xs">
            {n}
            <button type="button" aria-label={`Remove ${n}`} className="grid h-5 w-5 place-items-center rounded-full hover:bg-white"
              onClick={() => { onChange(value.filter((_, j) => j !== i)); setNames(names.filter((_, j) => j !== i)); }}>
              <X className="h-3 w-3" /></button>
          </span>
        ))}
      </div>
      {err && <p role="alert" className="mt-1 text-xs text-red-700">{err}</p>}
    </div>
  );
}
