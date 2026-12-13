/* Signal board: readings laid out as soft, grained cards on a light ground.

   Adapted from the "signal matrix board" design. The palette, mesh lights, grain, card shapes,
   head, view bar, range rows, scale and stacked columns are kept. The dot-matrix numbers are
   replaced by `Figure`: large editorial serif numerals (Instrument Serif) whose characters rise in
   one after another, so the board reads less like a tech product and more like a report.

   Everything here is presentational and driven by props. Pages pass real records; nothing in
   this file invents a value. Motion respects `prefers-reduced-motion`: with it, everything is
   shown at once and background video stands still. No control grows on hover. */
import { createContext, useContext, useRef, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { motion, useInView, useReducedMotion } from "framer-motion";
import { ArrowUpRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { GRAIN, MESH, SIGNAL } from "./signal-theme";

const ease = [0.22, 1, 0.36, 1] as const;

export { MESH, SIGNAL };

/* ---------- Motion and card context ---------- */

const BoardMotion = createContext<{ shown: boolean; reduce: boolean }>({ shown: true, reduce: true });
const CardTone = createContext<{ dark: boolean }>({ dark: false });

/** `on` is true once the board is in view, or immediately with reduced motion. */
function useMotion() {
  const { shown, reduce } = useContext(BoardMotion);
  return { on: shown || reduce, reduce };
}

const fg = (dark: boolean, alpha: number) => (dark ? `rgba(255,255,255,${alpha})` : alpha > 0.8 ? SIGNAL.ink : alpha > 0.66 ? SIGNAL.soft : SIGNAL.muted);

/* ---------- Board shell ---------- */

export function SignalBoard({ mark, name, title, description, actions, children, className }: {
  /** One or two letters in the brand square. */
  mark: string;
  name: string;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const reduce = useReducedMotion() ?? false;
  const ref = useRef<HTMLDivElement>(null);
  const shown = useInView(ref, { once: true, margin: "-10% 0px" });
  const on = shown || reduce;
  return (
    <BoardMotion.Provider value={{ shown, reduce }}>
      <section className={cn("w-full min-w-0", className)} style={{ color: SIGNAL.ink }}>
        <div ref={ref}>
          <motion.div initial={reduce ? false : { opacity: 0, y: 16 }} animate={on ? { opacity: 1, y: 0 } : { opacity: 0, y: 16 }}
            transition={{ duration: 0.7, ease }} className="flex flex-wrap items-start justify-between gap-6">
            <div className="flex min-w-0 flex-1 flex-wrap items-end gap-x-12 gap-y-5">
              <div>
                <div className="flex items-center gap-2.5">
                  <span className="grid h-6 w-6 place-items-center rounded-[8px] font-label text-[11px] font-semibold text-white"
                    style={{ background: SIGNAL.ink }}>{mark}</span>
                  <span className="font-label text-[13px] font-semibold">{name}</span>
                </div>
                <h2 className="mt-4 max-w-[16ch] font-display text-[30px] font-medium leading-[0.95] tracking-[-0.05em] sm:text-[42px] md:text-[46px]">
                  {title}
                </h2>
              </div>
              {description && (
                <p className="max-w-[46ch] font-label text-[14px] leading-[1.6]" style={{ color: SIGNAL.soft }}>{description}</p>
              )}
            </div>
            {actions && <div className="flex items-center gap-2">{actions}</div>}
          </motion.div>
          {children}
        </div>
      </section>
    </BoardMotion.Provider>
  );
}

/** Round icon button for the board head (refresh, ask the assistant, ...). */
export function BoardAction({ label, onClick, to, children }: { label: string; onClick?: () => void; to?: string; children: ReactNode }) {
  const cls = "grid h-11 w-11 place-items-center rounded-full transition-colors hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2";
  const style = { background: SIGNAL.card, color: SIGNAL.soft, outlineColor: SIGNAL.ink };
  if (to) return <Link to={to} aria-label={label} title={label} className={cls} style={style}>{children}</Link>;
  return <button type="button" aria-label={label} title={label} onClick={onClick} className={cls} style={style}>{children}</button>;
}

/** The view bar: one surface, several looks at the same records. */
export function BoardTabs<T extends string>({ views, value, onChange, label = "Views" }: {
  views: readonly { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  label?: string;
}) {
  const { on, reduce } = useMotion();
  const onKey = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const n = views.length;
    const next = e.key === "ArrowRight" ? (i + 1) % n : e.key === "ArrowLeft" ? (i - 1 + n) % n
      : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    const target = views[next];
    if (next < 0 || !target) return;
    e.preventDefault();
    onChange(target.id);
    (e.currentTarget.parentElement?.children[next] as HTMLElement | undefined)?.focus();
  };
  return (
    <motion.div initial={reduce ? false : { opacity: 0, y: 12 }} animate={on ? { opacity: 1, y: 0 } : { opacity: 0, y: 12 }}
      transition={{ duration: 0.6, ease, delay: reduce ? 0 : 0.1 }}
      className="mt-7 flex w-fit max-w-full gap-1 overflow-x-auto rounded-[14px] p-1" style={{ background: SIGNAL.card }}
      role="tablist" aria-label={label}>
      {views.map((v, i) => {
        const active = v.id === value;
        return (
          <button key={v.id} type="button" role="tab" aria-selected={active} tabIndex={active ? 0 : -1}
            onKeyDown={(e) => onKey(e, i)} onClick={() => onChange(v.id)}
            className="shrink-0 rounded-[10px] px-4 py-2 font-label text-[13px] font-medium transition-colors"
            style={{ background: active ? SIGNAL.ink : "transparent", color: active ? "#fff" : SIGNAL.soft }}>
            {v.label}
          </button>
        );
      })}
    </motion.div>
  );
}

/** Twelve-column grid. Pass the view id as `viewKey` so cards animate in again on a view change. */
export function BoardGrid({ viewKey, children, className }: { viewKey?: string; children: ReactNode; className?: string }) {
  return <div key={viewKey} className={cn("mt-4 grid gap-3.5 md:grid-cols-12", className)}>{children}</div>;
}

/* ---------- Cards ---------- */

/** Card with optional grain. The content sits over the grain; `media` (e.g. `VideoBed`) sits below both. */
export function SignalCard({ background = SIGNAL.card, media, grain = false, dark = false, delay = 0, className, children }: {
  background?: string;
  media?: ReactNode;
  grain?: boolean;
  dark?: boolean;
  delay?: number;
  className?: string;
  children: ReactNode;
}) {
  const { on, reduce } = useMotion();
  return (
    <CardTone.Provider value={{ dark }}>
      <motion.article initial={reduce ? false : { opacity: 0, y: 18 }} animate={on ? { opacity: 1, y: 0 } : { opacity: 0, y: 18 }}
        transition={{ duration: 0.7, ease, delay: reduce ? 0 : delay }}
        className={cn("relative isolate min-w-0 overflow-hidden rounded-[30px] p-5 md:rounded-[38px] md:p-6", className)}
        style={{ background, color: dark ? "#fff" : SIGNAL.ink }}>
        {media}
        {grain && (
          <span aria-hidden className="pointer-events-none absolute inset-0 z-[1]"
            style={{ backgroundImage: GRAIN, backgroundSize: "90px 90px", mixBlendMode: "soft-light", opacity: 0.5 }} />
        )}
        <div className="relative z-[2] flex h-full flex-col">{children}</div>
      </motion.article>
    </CardTone.Provider>
  );
}

/** A small tile inside a strip card (the summary row). */
export function SignalTile({ label, state, delay = 0, children, footnote, className }: {
  label: string;
  /** Colour of the status dot. */
  state?: string;
  delay?: number;
  children: ReactNode;
  footnote?: ReactNode;
  className?: string;
}) {
  const { on, reduce } = useMotion();
  return (
    <motion.div initial={reduce ? false : { opacity: 0, y: 10 }} animate={on ? { opacity: 1, y: 0 } : { opacity: 0, y: 10 }}
      transition={{ duration: 0.6, ease, delay: reduce ? 0 : delay }}
      className={cn("flex min-w-0 flex-col justify-between gap-6 rounded-[24px] p-4 md:rounded-[29px]", className)}
      style={{ background: SIGNAL.cell }}>
      <div className="flex items-center justify-between gap-3">
        <span className="font-label text-[12.5px]" style={{ color: SIGNAL.muted }}>{label}</span>
        {state && <span aria-hidden className="block h-[7px] w-[7px] rounded-full" style={{ background: state }} />}
      </div>
      <div className="flex items-end justify-between gap-3">
        {children}
        {footnote && <span className="text-right font-label text-[12px]" style={{ color: SIGNAL.muted }}>{footnote}</span>}
      </div>
    </motion.div>
  );
}

/** Self-hosted video as a card ground, under a gradient so type on it stays readable. Stands still with reduced motion. */
export function VideoBed({ src, poster, tint }: { src: string; poster?: string; tint?: string }) {
  const { reduce } = useMotion();
  return (
    <>
      <video aria-hidden className="pointer-events-none absolute inset-0 z-0 h-full w-full object-cover"
        src={reduce ? undefined : src} poster={poster} autoPlay={!reduce} muted loop playsInline preload="none" />
      <span aria-hidden className="pointer-events-none absolute inset-0 z-0"
        style={{ background: tint ?? "linear-gradient(155deg, rgba(18,22,28,0.72) 0%, rgba(18,22,28,0.4) 46%, rgba(18,22,28,0.68) 100%)" }} />
    </>
  );
}

export function CardHead({ kicker, title, sub, right }: { kicker: string; title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  const { dark } = useContext(CardTone);
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <div className="font-label text-[12px] font-semibold uppercase tracking-[0.14em]" style={{ color: dark ? "rgba(255,255,255,.78)" : SIGNAL.muted }}>
          {kicker}
        </div>
        <div className="mt-1.5 font-display text-[19px] font-semibold tracking-[-0.02em]">{title}</div>
        {sub && (
          <p className="mt-2 max-w-[38ch] font-label text-[13px] leading-[1.5]" style={{ color: dark ? "rgba(255,255,255,.86)" : SIGNAL.soft }}>{sub}</p>
        )}
      </div>
      {right}
    </div>
  );
}

/** Round arrow in a card corner. With `to` it is a real link to the full page. */
export function CardLink({ to, label }: { to?: string; label?: string }) {
  const { dark } = useContext(CardTone);
  const inner = <ArrowUpRight size={16} strokeWidth={1.5} color={dark ? "#fff" : SIGNAL.soft} />;
  const cls = "grid h-9 w-9 shrink-0 place-items-center rounded-full";
  const style = { background: dark ? "rgba(255,255,255,0.2)" : "rgba(255,255,255,0.75)" };
  if (to) return <Link to={to} aria-label={label ?? "Open"} title={label} className={cls} style={style}>{inner}</Link>;
  return <span aria-hidden className={cls} style={style}>{inner}</span>;
}

export function StatusPill({ text, dot = false, tone }: { text: ReactNode; dot?: boolean; tone?: string }) {
  const { dark } = useContext(CardTone);
  return (
    <span className="inline-flex shrink-0 items-center gap-2 rounded-full px-3 py-1.5 font-label text-[12px] font-medium"
      style={{ background: dark ? "rgba(255,255,255,0.34)" : "rgba(23,23,21,0.06)", color: dark ? "#fff" : SIGNAL.ink }}>
      {dot && <span className="block h-[7px] w-[7px] rounded-full" style={{ background: tone ?? SIGNAL.acid }} />}
      {text}
    </span>
  );
}

export function Chip({ children }: { children: ReactNode }) {
  const { dark } = useContext(CardTone);
  return (
    <span className="rounded-full px-2.5 py-1.5 font-label text-[11.5px]"
      style={{ background: dark ? "rgba(255,255,255,0.18)" : "#eeeeea", color: dark ? "#fff" : SIGNAL.soft }}>{children}</span>
  );
}

/** Small supporting text in the card's tone. */
export function Note({ children, className }: { children: ReactNode; className?: string }) {
  const { dark } = useContext(CardTone);
  return <p className={cn("font-label text-[13px] leading-[1.5]", className)} style={{ color: fg(dark, 0.76) }}>{children}</p>;
}

/* ---------- Figures ---------- */

const FIGURE_SIZE = {
  sm: "text-[42px]",
  md: "text-[54px]",
  lg: "text-[68px]",
  xl: "text-[78px] md:text-[96px]",
} as const;

/**
 * A reading set large in an editorial serif. Each character rises in on its own, so the number
 * still builds up the way the dot display did, without looking like a device readout. Screen
 * readers get the plain value once.
 */
export function Figure({ value, unit, size = "md", delay = 0, className }: {
  value: string;
  unit?: string;
  size?: keyof typeof FIGURE_SIZE;
  delay?: number;
  className?: string;
}) {
  const { on, reduce } = useMotion();
  const { dark } = useContext(CardTone);
  const hidden = { opacity: 0, y: "0.3em", filter: "blur(8px)" };
  return (
    <span className={cn("inline-flex min-w-0 items-baseline gap-2.5", className)}>
      <span className="sr-only">{unit ? `${value} ${unit}` : value}</span>
      <span aria-hidden className={cn("whitespace-nowrap font-figure leading-[0.86] tracking-[-0.025em]", FIGURE_SIZE[size])}>
        {[...value].map((ch, i) => (
          <motion.span key={i} className="inline-block" initial={reduce ? false : hidden}
            animate={on ? { opacity: 1, y: 0, filter: "blur(0px)" } : hidden}
            transition={{ duration: 0.75, ease, delay: reduce ? 0 : delay + i * 0.045 }}>
            {ch === " " ? " " : ch}
          </motion.span>
        ))}
      </span>
      {unit && <span aria-hidden className="font-label text-[15px]" style={{ color: dark ? "rgba(255,255,255,.74)" : SIGNAL.soft }}>{unit}</span>}
    </span>
  );
}

/* ---------- Data marks ---------- */

/** A scale of ticks with today's position bright. `at` runs 0 to 1. */
export function Scale({ at, labels, ticks = 22, delay = 0.4 }: { at: number; labels: [string, string, string]; ticks?: number; delay?: number }) {
  const { on, reduce } = useMotion();
  const mark = Math.round(Math.min(1, Math.max(0, at)) * (ticks - 1));
  return (
    <div className="relative mt-auto h-[74px]" aria-hidden>
      <motion.span className="absolute inset-x-0 bottom-7 h-px origin-left" style={{ background: "rgba(255,255,255,.24)" }}
        initial={reduce ? false : { scaleX: 0 }} animate={{ scaleX: on ? 1 : 0 }} transition={{ duration: 1, ease, delay: reduce ? 0 : delay }} />
      <div className="absolute inset-x-0 bottom-[27px] grid" style={{ gridTemplateColumns: `repeat(${ticks}, 1fr)` }}>
        {Array.from({ length: ticks }, (_, i) => (
          <motion.i key={i} className="block w-px origin-bottom justify-self-center"
            style={{ height: i === mark ? 30 : i % 4 === 3 ? 15 : 9, background: i === mark ? "#fff" : "rgba(255,255,255,.36)" }}
            initial={reduce ? false : { scaleY: 0 }} animate={{ scaleY: on ? 1 : 0 }}
            transition={{ duration: 0.4, ease, delay: reduce ? 0 : delay + 0.05 + i * 0.02 }} />
        ))}
      </div>
      <div className="absolute inset-x-0 bottom-0 flex justify-between font-label text-[11.5px]" style={{ color: "rgba(255,255,255,.62)" }}>
        {labels.map((l) => <span key={l}>{l}</span>)}
      </div>
    </div>
  );
}

/** Smooth path through the points of one series inside a box. */
function linePath(values: number[], w: number, h: number, pad: number, lo: number, hi: number): { d: string; last: [number, number] } {
  const span = hi - lo || 1;
  const pts = values.map((v, i): [number, number] => [
    pad + (values.length === 1 ? (w - 2 * pad) / 2 : (i * (w - 2 * pad)) / (values.length - 1)),
    h - pad - ((v - lo) / span) * (h - 2 * pad),
  ]);
  if (pts.length === 0) return { d: "", last: [0, 0] };
  let d = `M${pts[0]![0].toFixed(1)} ${pts[0]![1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1]!;
    const [x1, y1] = pts[i]!;
    const mx = (x0 + x1) / 2;
    d += `C${mx.toFixed(1)} ${y0.toFixed(1)} ${mx.toFixed(1)} ${y1.toFixed(1)} ${x1.toFixed(1)} ${y1.toFixed(1)}`;
  }
  return { d, last: pts[pts.length - 1]! };
}

/**
 * Lines drawn in, one per series, on a shared scale. The first series is the main one and ends in
 * a bright dot. Give `summary` for screen readers, since the drawing itself is decorative.
 */
export function Sparkline({ series, labels, summary, domain, height = 96, delay = 0.5 }: {
  series: { values: number[]; opacity?: number }[];
  labels?: string[];
  summary: string;
  domain?: [number, number];
  height?: number;
  delay?: number;
}) {
  const { on, reduce } = useMotion();
  const { dark } = useContext(CardTone);
  const all = series.flatMap((s) => s.values);
  if (all.length === 0) return null;
  const [lo, hi] = domain ?? [Math.min(0, ...all), Math.max(...all)];
  const W = 520;
  const H = 120;
  const stroke = (o: number) => (dark ? `rgba(255,255,255,${o})` : `rgba(23,23,21,${o})`);
  const paths = series.map((s) => linePath(s.values, W, H, 10, lo, hi));
  const main = paths[0]!;
  return (
    <div className="mt-auto pt-4" role="img" aria-label={summary}>
      <div className="relative" style={{ height }}>
        <svg viewBox={`0 0 ${W} ${H}`} className="absolute inset-0 h-full w-full" preserveAspectRatio="none" fill="none" aria-hidden>
          <line x1="10" y1={H - 10} x2={W - 10} y2={H - 10} stroke={stroke(0.16)} vectorEffect="non-scaling-stroke" />
          {paths.map((p, i) => (
            <motion.path key={i} d={p.d} stroke={stroke(series[i]?.opacity ?? (i === 0 ? 0.9 : 0.45))} strokeWidth={i === 0 ? 1.8 : 1.4}
              strokeLinecap="round" vectorEffect="non-scaling-stroke"
              initial={reduce ? false : { pathLength: 0 }} animate={{ pathLength: on ? 1 : 0 }}
              transition={{ duration: 1.4, ease, delay: reduce ? 0 : delay + i * 0.12 }} />
          ))}
        </svg>
        {/* The end dot sits in HTML so it stays round while the drawing stretches. */}
        <motion.span aria-hidden className="absolute block h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full"
          style={{ left: `${(main.last[0] / W) * 100}%`, top: `${(main.last[1] / H) * 100}%`, background: SIGNAL.acid,
            boxShadow: `0 0 0 5px ${dark ? "rgba(195,221,31,.22)" : "rgba(195,221,31,.3)"}` }}
          initial={reduce ? false : { scale: 0 }} animate={{ scale: on ? 1 : 0 }}
          transition={{ duration: 0.5, ease, delay: reduce ? 0 : delay + 1 }} />
      </div>
      {labels && labels.length > 0 && (
        <div className="mt-2 flex justify-between font-label text-[11.5px]" style={{ color: dark ? "rgba(255,255,255,.62)" : SIGNAL.muted }}>
          {labels.map((l, i) => <span key={`${l}-${i}`}>{l}</span>)}
        </div>
      )}
    </div>
  );
}

export interface ColumnPart { key: string; value: number; color: string }

/**
 * Stacked columns, each as tall as its total measured against the largest. Parts are listed from
 * the bottom up, so the darkest part can sit at the base.
 */
export function Columns({ items, summary, height = 168, delay = 0.3, gap = 12 }: {
  items: { label: string; title?: string; parts: ColumnPart[] }[];
  summary: string;
  height?: number;
  delay?: number;
  gap?: number;
}) {
  const { on, reduce } = useMotion();
  const totals = items.map((it) => it.parts.reduce((a, p) => a + Math.max(0, p.value), 0));
  const largest = Math.max(1, ...totals);
  const dense = items.length > 12;
  return (
    <div className="mt-7 flex flex-1 items-end" style={{ gap }} role="img" aria-label={summary}>
      {items.map((it, i) => {
        const total = totals[i] ?? 0;
        const tall = Math.max(total > 0 ? 4 : 2, (total / largest) * height);
        return (
          <div key={`${it.label}-${i}`} className="flex min-w-0 flex-1 flex-col items-center gap-2.5" title={it.title}>
            <div className={cn("flex w-full flex-col-reverse overflow-hidden", dense ? "rounded-[4px]" : "rounded-[10px]")}
              style={{ height: tall, background: total > 0 ? undefined : SIGNAL.track }}>
              {it.parts.map((p, pi) => (
                <motion.span key={p.key} aria-hidden className="block w-full origin-bottom"
                  style={{ height: total > 0 ? (Math.max(0, p.value) / total) * tall : 0, background: p.color }}
                  initial={reduce ? false : { scaleY: 0 }} animate={{ scaleY: on ? 1 : 0 }}
                  transition={{ duration: 0.6, ease, delay: reduce ? 0 : delay + i * (dense ? 0.015 : 0.05) + pi * 0.04 }} />
              ))}
            </div>
            <span aria-hidden className={cn("font-label text-[11.5px]", dense && i % 5 !== 0 && i !== items.length - 1 && "invisible")}
              style={{ color: SIGNAL.muted }}>{it.label}</span>
          </div>
        );
      })}
    </div>
  );
}

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="mt-5 flex flex-wrap gap-4">
      {items.map((l) => (
        <span key={l.label} className="flex items-center gap-2 font-label text-[12px]" style={{ color: SIGNAL.soft }}>
          <span aria-hidden className="block h-[9px] w-[9px] rounded-full" style={{ background: l.color }} />
          {l.label}
        </span>
      ))}
    </div>
  );
}

/**
 * One reading on a track. With `band`, the bright stretch is the expected range and the dot turns
 * amber outside it; anybody looking only for the dot sees at once whether it is inside.
 */
export function RangeRow({ name, value, unit, at, band, note, delay = 0.3 }: {
  name: string;
  value: string;
  unit?: string;
  /** Position of the reading, 0 to 1. */
  at: number;
  band?: [number, number];
  note?: ReactNode;
  delay?: number;
}) {
  const { on, reduce } = useMotion();
  const pos = Math.min(1, Math.max(0, at));
  const inside = band ? pos >= band[0] && pos <= band[1] : true;
  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex items-baseline justify-between gap-3">
        <span className="min-w-0 truncate font-label text-[13.5px] font-medium">{name}</span>
        <span className="shrink-0 font-label text-[13px]" style={{ color: SIGNAL.soft }}>
          <span className="font-figure text-[22px] leading-none">{value}</span>{unit ? ` ${unit}` : ""}
        </span>
      </div>
      <div className="relative h-[8px] w-full rounded-full" style={{ background: SIGNAL.track }}>
        {band ? (
          <span aria-hidden className="absolute inset-y-0 rounded-full"
            style={{ left: `${band[0] * 100}%`, width: `${(band[1] - band[0]) * 100}%`, background: inside ? "rgba(195,221,31,.55)" : "rgba(195,221,31,.3)" }} />
        ) : (
          <motion.span aria-hidden className="absolute inset-y-0 left-0 origin-left rounded-full" style={{ width: `${pos * 100}%`, background: "rgba(195,221,31,.55)" }}
            initial={reduce ? false : { scaleX: 0 }} animate={{ scaleX: on ? 1 : 0 }} transition={{ duration: 0.8, ease, delay: reduce ? 0 : delay }} />
        )}
        <motion.span aria-hidden className="absolute top-1/2 block h-[14px] w-[14px] -translate-x-1/2 -translate-y-1/2 rounded-full"
          style={{ left: `${pos * 100}%`, background: inside ? SIGNAL.ink : SIGNAL.rust, border: `2px solid ${SIGNAL.cell}` }}
          initial={reduce ? false : { scale: 0 }} animate={{ scale: on ? 1 : 0 }}
          transition={{ duration: 0.5, ease, delay: reduce ? 0 : delay + 0.2 }} />
      </div>
      {note && <span className="font-label text-[11.5px]" style={{ color: SIGNAL.muted }}>{note}</span>}
    </div>
  );
}

/** A filled meter on a dark card, with labels under it. `at` runs 0 to 1. */
export function Meter({ at, labels, delay = 0.5 }: { at: number; labels: [string, string, string]; delay?: number }) {
  const { on, reduce } = useMotion();
  const pos = Math.min(1, Math.max(0, at));
  return (
    <div className="mt-auto pt-6" aria-hidden>
      <div className="relative h-[10px] w-full rounded-full" style={{ background: "rgba(255,255,255,.2)" }}>
        <motion.span className="absolute inset-y-0 left-0 origin-left rounded-full" style={{ width: `${pos * 100}%`, background: "rgba(255,255,255,.86)" }}
          initial={reduce ? false : { scaleX: 0 }} animate={{ scaleX: on ? 1 : 0 }} transition={{ duration: 1, ease, delay: reduce ? 0 : delay }} />
        <motion.span className="absolute top-1/2 block h-[16px] w-[16px] -translate-x-1/2 -translate-y-1/2 rounded-full"
          style={{ left: `${pos * 100}%`, background: SIGNAL.acid, border: "2px solid rgba(255,255,255,.9)" }}
          initial={reduce ? false : { scale: 0 }} animate={{ scale: on ? 1 : 0 }} transition={{ duration: 0.5, ease, delay: reduce ? 0 : delay + 0.8 }} />
      </div>
      <div className="mt-2.5 grid grid-cols-3 font-label text-[11.5px]" style={{ color: "rgba(255,255,255,.62)" }}>
        <span>{labels[0]}</span><span className="text-center">{labels[1]}</span><span className="text-right">{labels[2]}</span>
      </div>
    </div>
  );
}

/* ---------- Ornaments (decorative only, never data) ---------- */

/** Rings running outwards from a bright core: used for the assistant card. */
export function SignalRings() {
  const { reduce } = useMotion();
  return (
    <div className="relative mx-auto my-auto h-[72px] w-[72px]" aria-hidden>
      {!reduce && [0, 1.8, 3.6].map((d) => (
        <motion.span key={d} className="absolute left-1/2 top-1/2 block h-[46px] w-[46px] -translate-x-1/2 -translate-y-1/2 rounded-full"
          style={{ border: "1px solid rgba(255,255,255,.45)" }}
          animate={{ scale: [0.72, 2.8], opacity: [0.42, 0] }} transition={{ duration: 5.4, repeat: Infinity, ease: "easeOut", delay: d }} />
      ))}
      {[62, 96].map((s, i) => (
        <span key={s} className="absolute left-1/2 top-1/2 block -translate-x-1/2 -translate-y-1/2 rounded-full"
          style={{ width: s, height: s, border: `1px solid rgba(255,255,255,${i === 0 ? 0.18 : 0.1})` }} />
      ))}
      <motion.span className="absolute left-1/2 top-1/2 grid h-[34px] w-[34px] -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full"
        style={{ background: "radial-gradient(circle at 35% 28%, #eaff86 0%, #c3dd1f 55%, #a8c112 100%)" }}
        animate={reduce ? undefined : { scale: [1, 1.06, 1] }} transition={{ duration: 4.4, repeat: Infinity, ease: "easeInOut" }}>
        <span className="block h-[10px] w-[10px] rounded-full" style={{ background: "#d2758c" }} />
      </motion.span>
    </div>
  );
}

const ORBITS = [
  { rx: 157, ry: 42, rot: -25, o: 0.66 },
  { rx: 138, ry: 60, rot: -17, o: 0.5 },
  { rx: 116, ry: 77, rot: -7, o: 0.38 },
  { rx: 94, ry: 92, rot: 8, o: 0.28 },
  { rx: 72, ry: 104, rot: 22, o: 0.2 },
];

/** Drawn-in orbits, a quiet ornament for wide cards. */
export function Orbits({ className }: { className?: string }) {
  const { on, reduce } = useMotion();
  return (
    <svg viewBox="0 0 604 250" className={cn("h-full w-full", className)} fill="none" aria-hidden>
      {ORBITS.map((o, i) => (
        <motion.ellipse key={i} cx="302" cy="125" rx={o.rx} ry={o.ry} transform={`rotate(${o.rot} 302 125)`}
          stroke={`rgba(255,255,255,${o.o})`} strokeWidth={1.2}
          initial={reduce ? false : { pathLength: 0 }} animate={{ pathLength: on ? 1 : 0 }}
          transition={{ duration: 1.4, ease, delay: reduce ? 0 : 0.6 + i * 0.08 }} />
      ))}
      <motion.circle cx="213" cy="150" r="8" fill={SIGNAL.acid} initial={reduce ? false : { scale: 0 }} animate={{ scale: on ? 1 : 0 }}
        transition={{ duration: 0.5, ease, delay: reduce ? 0 : 1.4 }} style={{ transformBox: "fill-box", transformOrigin: "center" }} />
      <circle cx="213" cy="150" r="15" fill="none" stroke="rgba(195,221,31,.24)" />
      <circle cx="467" cy="99" r="4" fill="rgba(255,255,255,.7)" />
    </svg>
  );
}
