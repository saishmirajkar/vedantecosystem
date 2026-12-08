import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { humanize, money } from "@/lib/format";

// Two-series palette with enough contrast in light mode; series are also labelled in the legend.
const C1 = "#1f3a5f";
const C2 = "#c9a227";

export function TrendChart({ data, x, series, currency }:
  { data: Record<string, unknown>[]; x: string; series: string[]; currency?: boolean }) {
  return (
    <div className="h-64">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="#e2e8f0" vertical={false} />
          <XAxis dataKey={x} tick={{ fontSize: 12, fill: "#64748b" }} tickLine={false} axisLine={false} />
          <YAxis tick={{ fontSize: 12, fill: "#64748b" }} tickLine={false} axisLine={false} width={70}
            tickFormatter={(v: number) => (currency ? money(v).replace(/\.00$/, "") : String(v))} />
          <Tooltip formatter={(v) => (currency ? money(Number(v)) : String(v))} labelStyle={{ color: "#0f172a" }} />
          <Legend formatter={(v: string) => humanize(v)} />
          {series.map((s, i) => <Line key={s} type="monotone" dataKey={s} stroke={i === 0 ? C1 : C2} strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function Bars({ data, x, y, horizontal }: { data: Record<string, unknown>[]; x: string; y: string; horizontal?: boolean }) {
  return (
    <div className="h-64">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout={horizontal ? "vertical" : "horizontal"} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="#e2e8f0" horizontal={!horizontal} vertical={!!horizontal} />
          {horizontal ? <>
            <XAxis type="number" allowDecimals={false} tick={{ fontSize: 12, fill: "#64748b" }} tickLine={false} axisLine={false} />
            <YAxis type="category" dataKey={x} width={140} tick={{ fontSize: 12, fill: "#334155" }} tickLine={false} axisLine={false} />
          </> : <>
            <XAxis dataKey={x} tick={{ fontSize: 12, fill: "#64748b" }} tickLine={false} axisLine={false} />
            <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: "#64748b" }} tickLine={false} axisLine={false} width={40} />
          </>}
          <Tooltip />
          <Bar dataKey={y} fill={C1} radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} maxBarSize={28} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
