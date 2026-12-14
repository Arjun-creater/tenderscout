import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AnalysisView } from "@/lib/api/types";
import { AnalysisScreen } from "./AnalysisScreen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const actions = vi.hoisted(() => ({
  getAnalysis: vi.fn(),
  submitDecision: vi.fn(),
  askQuestion: vi.fn(),
  startAnalysis: vi.fn(),
}));
vi.mock("@/lib/api/actions", () => actions);

/** Stands in for the browser's EventSource, so a test can push events by hand. */
class FakeEventSource {
  static all: FakeEventSource[] = [];
  listeners = new Map<string, Array<(e: MessageEvent) => void>>();
  closed = false;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(name: string, fn: (e: MessageEvent) => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), fn]);
  }
  close() {
    this.closed = true;
  }
  emit(name: string, data: unknown = {}) {
    for (const fn of this.listeners.get(name) ?? []) fn(new MessageEvent(name, { data: JSON.stringify(data) }));
  }
}

function analysis(over: Partial<AnalysisView> = {}): AnalysisView {
  return {
    id: "a1",
    company_id: "c1",
    tender_id: "t1",
    status: "running",
    model_name: "fake-llm",
    prompt_version: "bid-v3",
    recommendation: null,
    score: null,
    summary: null,
    reasons: [],
    requirements: [],
    check_results: [],
    risks: [],
    missing_documents: [],
    qa: [],
    checklist: [],
    drafts: [],
    decision: null,
    decided_by: null,
    decided_at: null,
    decision_note: null,
    error: null,
    created_at: "2026-12-12T08:00:00Z",
    updated_at: "2026-12-12T08:00:00Z",
    headline: null,
    ...over,
  };
}

const settled = analysis({
  status: "awaiting_decision",
  recommendation: "bid",
  score: 86,
  headline: "Bid, but check 1 high risk",
  reasons: ["All mandatory rules met."],
});

const screenFor = (initial: AnalysisView) =>
  render(<AnalysisScreen initial={initial} mainDocumentId="d1" actor="Arjun" companyId="c1" />);

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  Object.values(actions).forEach((f) => f.mockReset());
});

describe("live analysis", () => {
  it("follows the agents' steps, then shows the result when the run settles", async () => {
    screenFor(analysis());
    expect(FakeEventSource.all).toHaveLength(1);
    const es = FakeEventSource.all[0];
    expect(es.url).toMatch(/\/analyses\/a1\/events$/);

    act(() => es.emit("node", { node: "load_tender" }));
    expect(screen.getByText("Read the tender").parentElement?.textContent).toContain("(done)");
    expect(screen.getByText("Extract eligibility rules").parentElement?.textContent).toContain("(active)");

    actions.getAnalysis.mockResolvedValue(settled);
    act(() => es.emit("awaiting_decision", { status: "awaiting_decision" }));
    expect(await screen.findByText("Bid, but check 1 high risk")).toBeTruthy();
    expect(es.closed).toBe(true);
    expect(screen.getByRole("button", { name: "Bid: draft documents" })).toBeTruthy();
  });

  it("keeps listening when a replayed settle event is an old one", async () => {
    screenFor(analysis({ status: "running", recommendation: "bid" })); // answering a question
    const es = FakeEventSource.all[0];
    actions.getAnalysis.mockResolvedValue(analysis({ status: "running", recommendation: "bid" }));
    act(() => es.emit("awaiting_decision")); // from before the question was asked
    await waitFor(() => expect(actions.getAnalysis).toHaveBeenCalledTimes(1));
    expect(es.closed).toBe(false);
  });

  it("opens no stream for a settled analysis", () => {
    screenFor(settled);
    expect(FakeEventSource.all).toHaveLength(0);
  });
});

describe("decision", () => {
  it("asks for confirmation, records who decided, then follows the run again", async () => {
    actions.submitDecision.mockResolvedValue({ analysis_id: "a1", status: "running", events_url: "/x" });
    screenFor(settled);

    fireEvent.click(screen.getByRole("button", { name: "No bid" }));
    expect(actions.submitDecision).not.toHaveBeenCalled(); // nothing is sent before confirming
    fireEvent.change(screen.getByLabelText(/Note/), { target: { value: "Too far from Delhi" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm: no bid" }));

    await waitFor(() =>
      expect(actions.submitDecision).toHaveBeenCalledWith("a1", "no_bid", "Arjun", "Too far from Delhi"),
    );
    expect(await screen.findByText(/You decided: No bid/)).toBeTruthy();
    expect(FakeEventSource.all).toHaveLength(1); // the resumed run is followed live
  });

  it("shows why a decision wasn't accepted", async () => {
    actions.submitDecision.mockRejectedValue(new Error("The analysis isn't waiting for you right now."));
    screenFor(settled);
    fireEvent.click(screen.getByRole("button", { name: "Bid: draft documents" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm: bid" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/isn't waiting/);
  });
});

describe("a failed run", () => {
  it("offers a re-run, and a private upload instead of attaching to the shared tender", () => {
    const reason = "This tender has no PDF yet. Upload the tender PDF from the Tenders page to analyse it.";
    screenFor(analysis({ status: "failed", error: reason }));
    expect(screen.getByText(reason)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Run the analysis again" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Upload the tender PDF" }).getAttribute("href")).toBe("/tenders");
    expect(screen.queryByRole("button", { name: /Attach/ })).toBeNull();
  });
});
