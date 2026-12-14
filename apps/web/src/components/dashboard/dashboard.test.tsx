import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { BidsTable } from "@/components/bids/BidsTable";
import type { ActivityItem, AnalysisSummary, MatchView } from "@/lib/api/types";
import { ActivityFeed } from "./ActivityFeed";
import { MatchesTable } from "./MatchesTable";

// The Analyse button navigates with the App Router, which isn't mounted in a unit test.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const NOW = new Date("2026-12-12T04:30:00Z");

function match(over: Partial<MatchView> = {}): MatchView {
  return {
    tender_id: "t1",
    title: "Annual maintenance of CCTV at 40 metro stations",
    organization: "Pune Metro Rail",
    source: "cppp",
    source_ref: "PMRC/2026/CCTV/14",
    location: "Pune, MH",
    tender_status: "open",
    pdf_status: "parsed",
    value_estimate: "6400000.00",
    bid_deadline: "2026-12-21T09:30:00Z",
    llm_score: 86,
    embedding_score: 0.71,
    reason: "CCTV AMC in Maharashtra, within your value range.",
    concerns: [],
    notified_at: null,
    created_at: "2026-12-12T00:40:00Z",
    eligibility: { status: "not_analysed", label: "Not analysed", analysis_id: null },
    ...over,
  };
}

describe("MatchesTable", () => {
  it("shows a row with value, days left, match % and the eligibility chip", () => {
    render(<MatchesTable matches={[match()]} companyId="c1" now={NOW} empty="none" />);
    const row = screen.getByText(/Annual maintenance of CCTV/).closest("tr")!;
    const cells = within(row);
    expect(cells.getByText("Pune Metro Rail · CPPP · Pune, MH")).toBeTruthy();
    expect(cells.getByText("₹64 L")).toBeTruthy();
    expect(cells.getByText("9 days left")).toBeTruthy();
    expect(cells.getByText("86%")).toBeTruthy();
    expect(cells.getByText("Not analysed")).toBeTruthy();
    expect(cells.getByRole("button", { name: "Analyse" })).toBeTruthy();
  });

  it("links to the analysis once there is one, instead of starting another", () => {
    const analysed = match({
      eligibility: { status: "eligible", label: "Eligible · 2 risks", analysis_id: "a1" },
    });
    render(<MatchesTable matches={[analysed]} companyId="c1" now={NOW} empty="none" />);
    expect(screen.queryByRole("button", { name: "Analyse" })).toBeNull();
    expect(screen.getByRole("link", { name: "Open" }).getAttribute("href")).toBe("/analyses/a1");
    expect(screen.getByText("Eligible · 2 risks").className).toContain("text-good");
  });

  it("analyses a GeM tender directly: its PDF is fetched as the first step", () => {
    render(<MatchesTable matches={[match({ source: "gem", pdf_status: "available" })]} companyId="c1" now={NOW} empty="none" />);
    expect(screen.getByRole("button", { name: "Analyse" }).getAttribute("title")).toMatch(/downloaded from GeM/);
  });

  it("points to a private upload when TenderScout can't fetch the PDF", () => {
    // Shared tenders take no attachments (Phase 12d): the person uploads the
    // PDF as their own tender instead.
    render(<MatchesTable matches={[match({ source: "cppp", pdf_status: "none" })]} companyId="c1" now={NOW} empty="none" />);
    expect(screen.queryByRole("button", { name: "Analyse" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Attach/ })).toBeNull();
    expect(screen.getByText("PDF not available")).toBeTruthy();
    expect(screen.getByText(/CPPP needs a CAPTCHA to download/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Upload it" }).getAttribute("href")).toBe("/tenders");
  });

  it("shows the empty message", () => {
    render(<MatchesTable matches={[]} companyId="c1" now={NOW} empty="Nothing here" />);
    expect(screen.getByText("Nothing here")).toBeTruthy();
  });
});

describe("ActivityFeed", () => {
  it("groups by IST day and links analysis items", () => {
    const items: ActivityItem[] = [
      { at: "2026-12-12T02:30:00Z", kind: "analysis", text: "Analysis ready", detail: "CCTV AMC · Bid", highlight: true, analysis_id: "a1" },
      { at: "2026-12-11T19:00:00Z", kind: "matching", text: "12 matches", detail: null, highlight: false, analysis_id: null },
      { at: "2026-12-11T10:00:00Z", kind: "fetch", text: "Fetched 40 tenders from CPPP", detail: null, highlight: false, analysis_id: null },
    ];
    render(<ActivityFeed items={items} />);
    const days = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(days).toEqual(["Saturday 12 December", "Friday 11 December"]);
    expect(screen.getByRole("link", { name: "Analysis ready" }).getAttribute("href")).toBe("/analyses/a1");
    expect(screen.getByText("08:00")).toBeTruthy(); // 02:30 UTC in IST
  });
});

describe("BidsTable", () => {
  it("shows the agent's call and the human decision separately", () => {
    const a: AnalysisSummary = {
      id: "a1",
      tender_id: "t1",
      tender_title: "CCTV AMC",
      organization: "Pune Metro Rail",
      value_estimate: "6400000",
      bid_deadline: "2026-12-21T09:30:00Z",
      status: "completed",
      recommendation: "no_bid",
      decision: "bid",
      score: 61.5,
      headline: "Don't bid: you don't meet the turnover requirement",
      created_at: "2026-12-11T10:00:00Z",
      updated_at: "2026-12-12T03:00:00Z",
    };
    render(<BidsTable analyses={[a]} now={NOW} />);
    expect(screen.getByText("No bid")).toBeTruthy();
    expect(screen.getByText("62/100")).toBeTruthy();
    expect(screen.getByText("Bidding")).toBeTruthy();
    expect(screen.getByRole("link", { name: "CCTV AMC" }).getAttribute("href")).toBe("/analyses/a1");
  });
});
