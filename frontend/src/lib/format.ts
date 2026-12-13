export interface Locale {
  currency: string;
  locale: string;
  timezone: string;
}

let current: Locale = { currency: "INR", locale: "en-IN", timezone: "Asia/Kolkata" };

export function setLocale(l: Partial<Locale>): void {
  current = { ...current, ...Object.fromEntries(Object.entries(l).filter(([, v]) => v)) };
}

export function money(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (Number.isNaN(n)) return String(v);
  return new Intl.NumberFormat(current.locale, { style: "currency", currency: current.currency }).format(n);
}

/** "₹16.02L": short money for large figures; exact amounts stay with `money`. */
export function moneyCompact(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (Number.isNaN(n)) return String(v);
  if (Math.abs(n) < 1000) return money(n);
  return new Intl.NumberFormat(current.locale, { style: "currency", currency: current.currency, notation: "compact",
    maximumFractionDigits: 2 }).format(n);
}

/** "84.2" from a percentage (no sign); "—" when unknown. */
export function pctNumber(v: number | null | undefined, digits = 1): string {
  return v === null || v === undefined || Number.isNaN(v) ? "—" : v.toFixed(digits);
}

export function date(v: string | null | undefined): string {
  if (!v) return "—";
  const d = v.length === 10 ? new Date(`${v}T00:00:00`) : new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  const opts: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };
  if (v.length > 10) opts.timeZone = current.timezone;
  return new Intl.DateTimeFormat(current.locale, opts).format(d);
}

export function dateTime(v: string | null | undefined): string {
  if (!v) return "—";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  const year = (x: Date) => new Intl.DateTimeFormat("en", { year: "numeric", timeZone: current.timezone }).format(x);
  return new Intl.DateTimeFormat(current.locale, {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: current.timezone,
    // the year is shown whenever it is not the current one, so far-off dates are never mistaken for this year's
    ...(year(d) !== year(new Date()) ? { year: "numeric" } : {}),
  }).format(d);
}

export function humanize(s: string | null | undefined): string {
  if (!s) return "—";
  return s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** Today's date (YYYY-MM-DD) in the company timezone. */
export function todayISO(offsetDays = 0): string {
  const d = new Date(Date.now() + offsetDays * 86400000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: current.timezone }).format(d);
}

/** ISO datetime with the company's UTC offset for a local date and HH:MM. */
export function localDateTime(day: string, hhmm: string): string {
  const probe = new Date(`${day}T${hhmm}:00Z`);
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: current.timezone, timeZoneName: "longOffset",
  }).formatToParts(probe);
  const off = parts.find((p) => p.type === "timeZoneName")?.value.replace("GMT", "") || "+00:00";
  return `${day}T${hhmm}:00${off === "" ? "+00:00" : off}`;
}

/** Render any card/table cell value readably. */
export function cell(key: string, v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (Array.isArray(v)) return v.map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join(", ");
  if (typeof v === "object") return Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k}: ${x}`).join(", ");
  const s = String(v);
  const numeric = /^-?\d+(\.\d+)?$/.test(s);
  // Counts ("units_overdue", "open_count") and rates ("collection_rate", already in percent) are not money.
  if (numeric && /(^units_|^num_|_count$|^count)/.test(key)) return s;
  if (numeric && /(_rate|percent|pct)/.test(key)) return `${s}%`;
  if (/(fee|total|amount|price|outstanding|overdue|billed|collected|spend|cost|credit|balance|tax)/.test(key) &&
    /^-?\d+(\.\d+)?$/.test(s)) return money(s);
  if (/^\d{4}-\d{2}-\d{2}T/.test(s)) return dateTime(s);
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return date(s);
  return humanize(s);
}

/** "Due 18 Dec" for a future date, "Overdue since 11 Nov" for a past one. */
export function dueLabel(day: string | null | undefined): string | undefined {
  if (!day) return undefined;
  return day < todayISO() ? `Overdue since ${date(day)}` : `Next due ${date(day)}`;
}
