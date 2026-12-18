// Several-day visitor passes (Vedant edition): a date range plus daily hours, any number of entries within them.
import { dateTime, localDateTime } from "@/lib/format";

export interface PassLike {
  valid_from?: unknown;
  valid_until?: unknown;
  daily_start?: unknown;
  daily_end?: unknown;
  single_use?: unknown;
  use_count?: unknown;
}

/** "10:00:00" → "10:00". */
export function hhmm(t: unknown): string {
  return typeof t === "string" ? t.slice(0, 5) : "";
}

export function isSeveralDay(p: PassLike): boolean {
  return Boolean(p.daily_start && p.daily_end);
}

/** Days from one YYYY-MM-DD to another, both counted ("2026-12-20".."2026-12-23" → 4). */
export function dayCount(first: string, last: string): number {
  const a = Date.parse(`${first}T00:00:00Z`);
  const b = Date.parse(`${last}T00:00:00Z`);
  if (Number.isNaN(a) || Number.isNaN(b)) return 0;
  return Math.round((b - a) / 86400000) + 1;
}

export const MAX_PASS_DAYS = 30;

/** What is wrong with a several-day form, or null when it can be sent. */
export function severalDayProblem(f: { first: string; last: string; from: string; until: string }): string | null {
  const days = dayCount(f.first, f.last);
  if (days < 1) return "The last day must be on or after the first day.";
  if (days > MAX_PASS_DAYS) return `A pass can cover at most ${MAX_PASS_DAYS} days.`;
  if (!f.from || !f.until || f.until <= f.from) return "The daily end time must be after the start time.";
  return null;
}

/** The request body fields for a several-day pass. */
export function severalDayBody(f: { first: string; last: string; from: string; until: string }) {
  return {
    valid_from: localDateTime(f.first, f.from), valid_until: localDateTime(f.last, f.until),
    daily_start: f.from, daily_end: f.until, single_use: false,
  };
}

const shortDay = (v: unknown, timeZone: string) =>
  new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone }).format(new Date(String(v)));

/** "20 Dec – 23 Dec · 10:00–22:00 each day" or, for a one-day pass, "20 Dec, 10:00 am – 20 Dec, 10:00 pm". */
export function passWindowLabel(p: PassLike, timeZone = "Asia/Kolkata"): string {
  if (!isSeveralDay(p)) return `${dateTime(String(p.valid_from))} – ${dateTime(String(p.valid_until))}`;
  const a = shortDay(p.valid_from, timeZone);
  const b = shortDay(p.valid_until, timeZone);
  return `${a === b ? a : `${a} – ${b}`} · ${hhmm(p.daily_start)}–${hhmm(p.daily_end)} each day`;
}

export function entriesLabel(p: PassLike): string {
  const n = Number(p.use_count ?? 0);
  if (p.single_use) return n ? "Used" : "One entry";
  return n === 1 ? "Entered once" : n ? `Entered ${n} times` : "Not used yet";
}

/** The gate's line for a several-day pass: "Several-day pass · day 2 of 4 · 10:00–22:00 daily · entered 3 times". */
export function gatePassLine(p: PassLike, dayOf?: number, days?: number): string | null {
  if (!isSeveralDay(p)) return null;
  const n = Number(p.use_count ?? 0);
  return [
    "Several-day pass",
    dayOf && days ? `day ${dayOf} of ${days}` : null,
    `${hhmm(p.daily_start)}–${hhmm(p.daily_end)} daily`,
    n === 0 ? "first visit" : n === 1 ? "entered once before" : `entered ${n} times before`,
  ].filter(Boolean).join(" · ");
}
