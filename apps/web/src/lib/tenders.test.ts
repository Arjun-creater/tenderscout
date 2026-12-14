import { describe, expect, it } from "vitest";
import {
  missingPdfReason,
  filterMatches,
  groupByDay,
  isClosingSoon,
  latestPerTender,
  matchPercent,
  parseMatchFilter,
  stillOpen,
  tenderLine,
} from "./tenders";

// 12 Dec 2026, 10:00 IST. (Vitest runs in New York time, so these also check
// that "days left" and day headings use Indian dates, not the machine's.)
const NOW = new Date("2026-12-12T04:30:00Z");

const row = (status: string, deadline: string | null) => ({
  eligibility: { status },
  bid_deadline: deadline,
});

describe("matched-tender filters", () => {
  it("reads ?f= and falls back to all", () => {
    expect(parseMatchFilter("eligible")).toBe("eligible");
    expect(parseMatchFilter(["closing", "x"])).toBe("closing");
    expect(parseMatchFilter("nonsense")).toBe("all");
    expect(parseMatchFilter(undefined)).toBe("all");
  });

  it("closing soon means today up to 7 days ahead, in IST", () => {
    // 19 Dec 23:30 IST is 7 IST days away, though it's still the 19th 13:00 in New York.
    expect(isClosingSoon("2026-12-19T18:00:00Z", NOW)).toBe(true);
    // 20 Dec 00:30 IST: 8 days, though New York still says the 19th.
    expect(isClosingSoon("2026-12-19T19:00:00Z", NOW)).toBe(false);
    expect(isClosingSoon("2026-12-12T12:00:00Z", NOW)).toBe(true);
    expect(isClosingSoon("2026-12-11T12:00:00Z", NOW)).toBe(false);
    expect(isClosingSoon(null, NOW)).toBe(false);
  });

  it("filters rows", () => {
    const rows = [row("eligible", "2027-01-30T10:00:00Z"), row("missing_docs", "2026-12-15T10:00:00Z")];
    expect(filterMatches(rows, "all", NOW)).toHaveLength(2);
    expect(filterMatches(rows, "eligible", NOW)).toEqual([rows[0]]);
    expect(filterMatches(rows, "closing", NOW)).toEqual([rows[1]]);
  });

  it("hides closed tenders and ones whose deadline passed", () => {
    expect(stillOpen({ tender_status: "open", bid_deadline: "2026-12-12T15:00:00Z" }, NOW)).toBe(true);
    expect(stillOpen({ tender_status: "open", bid_deadline: null }, NOW)).toBe(true);
    expect(stillOpen({ tender_status: "open", bid_deadline: "2026-12-11T15:00:00Z" }, NOW)).toBe(false);
    expect(stillOpen({ tender_status: "awarded", bid_deadline: null }, NOW)).toBe(false);
  });
});

describe("display helpers", () => {
  it("shows the rerank score only", () => {
    expect(matchPercent({ llm_score: 85.6 })).toBe(86);
    expect(matchPercent({ llm_score: null })).toBeNull();
  });

  it("joins the tender line, skipping blanks", () => {
    expect(tenderLine({ organization: "Pune Metro Rail", source: "cppp", location: "Pune, MH" })).toBe(
      "Pune Metro Rail · CPPP · Pune, MH",
    );
    expect(tenderLine({ organization: null, source: "manual", location: undefined })).toBe("Uploaded");
  });

  it("keeps only the newest analysis per tender", () => {
    const list = [
      { id: "a3", tender_id: "t1" },
      { id: "a2", tender_id: "t2" },
      { id: "a1", tender_id: "t1" },
    ];
    expect(latestPerTender(list).map((a) => a.id)).toEqual(["a3", "a2"]);
  });

  it("groups by IST day, in order", () => {
    const items = [
      { at: "2026-12-12T03:00:00Z" }, // 08:30 IST on the 12th
      { at: "2026-12-11T19:00:00Z" }, // 00:30 IST on the 12th (New York: the 11th)
      { at: "2026-12-11T10:00:00Z" },
    ];
    const groups = groupByDay(items, (i) => i.at);
    expect(groups.map((g) => [g.day, g.items.length])).toEqual([
      ["Saturday 12 December", 2],
      ["Friday 11 December", 1],
    ]);
  });
});

it("says why a tender's PDF isn't available", () => {
  expect(missingPdfReason("cppp", "none")).toBe("CPPP needs a CAPTCHA to download");
  expect(missingPdfReason("state", "none")).toBe("State portal needs a CAPTCHA to download");
  expect(missingPdfReason("gem", "none")).toBe("No document link on GeM");
  expect(missingPdfReason("manual", "none")).toBe("No PDF yet");
  expect(missingPdfReason("gem", "failed")).toMatch(/couldn't be read/);
  expect(missingPdfReason("gem", "rejected")).toMatch(/isn't a tender/);
});
