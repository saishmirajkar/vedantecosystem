import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { humanize, money } from "@/lib/format";

// Signal palette: ink and amber, distinct in hue and lightness; series are also labelled in the legend.
const C1 = "#171715";
const C2 = "#d08a4e";
const GRID = "#e3e3dd";
const TICK = { fontSize: 12, fill: "#6b6963", fontFamily: "Figtree, Arial, sans-serif" };
const TIP = { contentStyle: { borderRadius: 14, border: "none", boxShadow: "0 8px 24px rgba(23,23,21,.12)", fontFamily: "Figtree, Arial, sans-serif", fontSize: 13 },
  labelStyle: { color: "#171715" } };

export function TrendChart({ data, x, series, currency }:
  { data: Record<string, unknown>[]; x: string; series: string[]; currency?: boolean }) {
  return (
    <div className="h-64">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis dataKey={x} tick={TICK} tickLine={false} axisLine={false} />
          <YAxis tick={TICK} tickLine={false} axisLine={false} width={70}
            tickFormatter={(v: number) => (currency ? money(v).replace(/\.00$/, "") : String(v))} />
          <Tooltip {...TIP} formatter={(v) => (currency ? money(Number(v)) : String(v))} />
          <Legend iconType="circle" wrapperStyle={{ fontFamily: "Figtree, Arial, sans-serif", fontSize: 13 }} formatter={(v: string) => humanize(v)} />
          {series.map((s, i) => <Line key={s} type="monotone" dataKey={s} stroke={i === 0 ? C1 : C2} strokeWidth={2} dot={{ r: 3, strokeWidth: 0, fill: i === 0 ? C1 : C2 }} isAnimationActive={false} />)}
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
          <CartesianGrid stroke={GRID} horizontal={!horizontal} vertical={!!horizontal} />
          {horizontal ? <>
            <XAxis type="number" allowDecimals={false} tick={TICK} tickLine={false} axisLine={false} />
            <YAxis type="category" dataKey={x} width={140} tick={{ ...TICK, fill: "#44433e" }} tickLine={false} axisLine={false} />
          </> : <>
            <XAxis dataKey={x} tick={TICK} tickLine={false} axisLine={false} />
            <YAxis allowDecimals={false} tick={TICK} tickLine={false} axisLine={false} width={40} />
          </>}
          <Tooltip {...TIP} cursor={{ fill: "rgba(23,23,21,.04)" }} />
          <Bar dataKey={y} fill={C1} radius={horizontal ? [0, 8, 8, 0] : [8, 8, 0, 0]} maxBarSize={28} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
