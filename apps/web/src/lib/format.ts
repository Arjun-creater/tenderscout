/**
 * Formatting in the units Indian tenders use (lakh, crore) and in IST.
 *
 * Every date is formatted with an explicit time zone, so the server render
 * and the browser render produce the same text (no hydration mismatch, and
 * a user abroad still sees deadlines in IST, as the tender states them).
 */

export const TIME_ZONE = "Asia/Kolkata";
const LAKH = 100_000;
const CRORE = 10_000_000;

/** A deadline this close is shown as urgent (the mockups mark 8 and 11 days red). */
export const URGENT_DAYS = 12;

type Amount = number | string | null | undefined;

function toNumber(v: Amount): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

/** Trim a fixed-point number: 3.0 -> "3", 1.80 -> "1.8", 1.28 -> "1.28". */
function trim(n: number, digits: number): string {
  const fixed = n.toFixed(digits);
  // Only zeros after a decimal point: "20" must stay "20".
  return fixed.includes(".") ? fixed.replace(/\.?0+$/, "") : fixed;
}

/** ₹64 L, ₹1.28 L, ₹1.8 Cr, ₹3 Cr, ₹45,000. Null for an unknown amount. */
export function inrShort(v: Amount): string | null {
  const n = toNumber(v);
  if (n === null) return null;
  if (n >= CRORE) return `₹${trim(n / CRORE, n >= 10 * CRORE ? 0 : 1)} Cr`;
  if (n >= LAKH) return `₹${trim(n / LAKH, n >= 10 * LAKH ? 0 : 2)} L`;
  return `₹${Math.round(n).toLocaleString("en-IN")}`;
}

function parts(iso: string, options: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, ...options }).format(
    new Date(iso),
  );
}

/** "21 Dec" */
export function shortDate(iso: string): string {
  return parts(iso, { day: "numeric", month: "short" });
}

/** "14 Jan 2027" */
export function longDate(iso: string): string {
  return parts(iso, { day: "numeric", month: "short", year: "numeric" });
}

/** "Mar 2025" */
export function monthYear(iso: string): string {
  return parts(iso, { month: "short", year: "numeric" });
}

/** "21 Dec, 15:00" */
export function deadline(iso: string): string {
  return `${shortDate(iso)}, ${parts(iso, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}`;
}

/** "06:11" */
export function clockTime(iso: string): string {
  return parts(iso, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}

/** "Thursday, 10 December" */
export function dayHeading(iso: string): string {
  return parts(iso, { weekday: "long", day: "numeric", month: "long" });
}

/** Whole days from now until the deadline (IST calendar days); negative once past. */
export function daysLeft(iso: string, now: Date = new Date()): number {
  const day = (d: Date) =>
    Date.UTC(
      ...(parts(d.toISOString(), { year: "numeric", month: "numeric", day: "numeric" })
        .split("/")
        .reverse()
        .map(Number) as [number, number, number]),
    );
  return Math.round((day(new Date(iso)) - day(now)) / 86_400_000);
}

export function daysLeftLabel(days: number): string {
  if (days < 0) return "closed";
  if (days === 0) return "closes today";
  return `${days} day${days === 1 ? "" : "s"} left`;
}

/** "Good morning" / "Good afternoon" / "Good evening", by the hour in IST. */
export function greeting(now: Date = new Date()): string {
  const hour = Number(parts(now.toISOString(), { hour: "numeric", hourCycle: "h23" }));
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

/** "27AAB••••••1Z5": identity numbers are shown masked on screen. */
export function mask(value: string | null | undefined, keepStart = 5, keepEnd = 3): string {
  if (!value) return "—";
  if (value.length <= keepStart + keepEnd) return value;
  return `${value.slice(0, keepStart)}${"•".repeat(6)}${value.slice(-keepEnd)}`;
}

/** "2022-23" -> "FY 2022–23" */
export function financialYear(fy: string): string {
  return `FY ${fy.replace("-", "–")}`;
}
