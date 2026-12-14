/**
 * Pure helpers for the dashboard, Tenders and My bids pages: no fetching,
 * so they're unit-tested directly (tenders.test.ts).
 */
import { dayHeading, daysLeft } from "./format";

export const CLOSING_SOON_DAYS = 7;

export type MatchFilter = "all" | "eligible" | "closing";

/** ?f=eligible → "eligible"; anything unknown falls back to "all". */
export function parseMatchFilter(raw: string | string[] | undefined): MatchFilter {
  const v = Array.isArray(raw) ? raw[0] : raw;
  return v === "eligible" || v === "closing" ? v : "all";
}

/** Open for bids and closing within a week (today counts). */
export function isClosingSoon(deadlineIso: string | null | undefined, now: Date): boolean {
  if (!deadlineIso) return false;
  const d = daysLeft(deadlineIso, now);
  return d >= 0 && d <= CLOSING_SOON_DAYS;
}

/**
 * Still worth showing: open, and the deadline (if known) not yet passed. The
 * listing's status lags behind (a portal is re-fetched daily), so the
 * deadline is checked too.
 */
export function stillOpen(
  t: { tender_status: string; bid_deadline?: string | null },
  now: Date,
): boolean {
  return t.tender_status === "open" && (!t.bid_deadline || daysLeft(t.bid_deadline, now) >= 0);
}

interface Filterable {
  bid_deadline?: string | null;
  eligibility: { status: string };
}

export function filterMatches<T extends Filterable>(rows: T[], filter: MatchFilter, now: Date): T[] {
  switch (filter) {
    case "eligible":
      return rows.filter((m) => m.eligibility.status === "eligible");
    case "closing":
      return rows.filter((m) => isClosingSoon(m.bid_deadline, now));
    default:
      return rows;
  }
}

/**
 * The "Match" column: the LLM rerank score (0–100). Tenders that only got an
 * embedding score never reached the rerank (it sees the top 20 only), so they
 * show no percentage rather than a cosine similarity dressed up as one.
 */
export function matchPercent(m: { llm_score?: number | null }): number | null {
  return m.llm_score == null ? null : Math.round(m.llm_score);
}

const SOURCES: Record<string, string> = {
  gem: "GeM",
  cppp: "CPPP",
  state: "State portal",
  manual: "Uploaded",
};

export function sourceLabel(source: string): string {
  return SOURCES[source] ?? source;
}

/** "Pune Metro Rail · CPPP · Pune, MH": the line under a tender's title. */
export function tenderLine(t: {
  organization?: string | null;
  source: string;
  location?: string | null;
}): string {
  return [t.organization, sourceLabel(t.source), t.location].filter(Boolean).join(" · ");
}

/**
 * The newest analysis of each tender, from a newest-first list (as the API
 * returns it). Re-running an analysis shouldn't list the tender twice.
 */
export function latestPerTender<T extends { tender_id: string }>(newestFirst: T[]): T[] {
  const seen = new Set<string>();
  return newestFirst.filter((a) => !seen.has(a.tender_id) && seen.add(a.tender_id));
}

/** Items grouped under IST day headings ("Thursday, 10 December"), keeping their order. */
export function groupByDay<T>(items: T[], at: (item: T) => string): Array<{ day: string; items: T[] }> {
  const groups: Array<{ day: string; items: T[] }> = [];
  for (const item of items) {
    const day = dayHeading(at(item));
    const last = groups.at(-1);
    if (last?.day === day) last.items.push(item);
    else groups.push({ day, items: [item] });
  }
  return groups;
}

/**
 * Why a tender can't be analysed as it is. GeM documents are public and are
 * downloaded when the tender is analysed; for the rest, the person uploads
 * the PDF as their own (private) tender. Nobody attaches files to a shared,
 * fetched tender (Phase 12d).
 */
export function missingPdfReason(source: string, pdfStatus: string): string {
  if (pdfStatus === "failed") return "The PDF couldn't be read";
  if (pdfStatus === "rejected") return "The PDF isn't a tender document";
  if (source === "cppp" || source === "state") {
    return `${sourceLabel(source)} needs a CAPTCHA to download`;
  }
  if (source === "gem") return "No document link on GeM";
  return "No PDF yet";
}

/** An uploaded PDF that didn't look like a tender, and why (NotATender shows it). */
export interface Rejected {
  tenderId: string;
  documentId: string;
  reason: string;
}

// Kept here, not in the "use client" NotATender module: the Tenders page is a
// Server Component, and a server can't call a function exported from a client file.
/** The rejected PDF of a tender, if the person's company uploaded it. */
export function rejectedOf(t: {
  id: string;
  documents?: { id: string; parse_status: string; parse_error?: string | null; uploaded_by_you?: boolean }[];
}): Rejected | null {
  const doc = t.documents?.find((d) => d.parse_status === "rejected" && d.uploaded_by_you);
  if (!doc) return null;
  return {
    tenderId: t.id,
    documentId: doc.id,
    reason: doc.parse_error ?? "This doesn't look like a tender document.",
  };
}
