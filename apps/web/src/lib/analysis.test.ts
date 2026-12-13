import { describe, expect, it } from "vitest";
import { eligibilityRows, phase, type Requirement, sortRisks, steps, type Risk, waiverLabel } from "./analysis";

type A = Parameters<typeof steps>[0];
const a = (status: A["status"], recommendation: A["recommendation"] = null, decision: A["decision"] = null): A => ({
  status,
  recommendation,
  decision,
});
const states = (list: ReturnType<typeof steps>) => Object.fromEntries(list.map((s) => [s.key, s.state]));

describe("phase", () => {
  it("tells a first run from a run resumed by a question or a decision", () => {
    expect(phase(a("pending"))).toBe("queued");
    expect(phase(a("running"))).toBe("analysing");
    expect(phase(a("awaiting_decision", "bid"))).toBe("deciding");
    expect(phase(a("running", "bid"))).toBe("answering");
    expect(phase(a("running", "bid", "bid"))).toBe("drafting");
    expect(phase(a("completed", "bid", "no_bid"))).toBe("done");
    expect(phase(a("failed"))).toBe("failed");
  });
});

describe("steps", () => {
  it("marks steps done as the stream reports them, and the next one active", () => {
    const s = states(steps(a("running"), new Set(["load_tender", "extract_requirements"])));
    expect(s.load_tender).toBe("done");
    expect(s.validate_citations).toBe("active");
    expect(s.reconcile_requirements).toBe("pending");
    expect(s.human_decision).toBe("pending");
  });

  it("runs the four checks at the same time", () => {
    const seen = new Set(["load_tender", "extract_requirements", "validate_citations", "reconcile_requirements", "risk_analyzer"]);
    const s = states(steps(a("running"), seen));
    expect([s.financial_checker, s.experience_checker, s.certificate_checker]).toEqual(["active", "active", "active"]);
    expect(s.risk_analyzer).toBe("done");
    expect(s.aggregator).toBe("pending");
  });

  it("needs no events for a settled run: a page opened later shows it all done", () => {
    const s = states(steps(a("awaiting_decision", "needs_review"), new Set()));
    expect(s.aggregator).toBe("done");
    expect(s.human_decision).toBe("waiting");
    expect(s.draft_documents).toBeUndefined();
  });

  it("shows a question being answered", () => {
    const list = steps(a("running", "bid"), new Set());
    expect(list.at(-1)).toMatchObject({ key: "human_decision", label: "Answering your question", state: "active" });
  });

  it("adds the drafting steps after a decision to bid", () => {
    const s = states(steps(a("running", "bid", "bid"), new Set(["draft_documents"])));
    expect(s.human_decision).toBe("done");
    expect(s.draft_documents).toBe("done");
    expect(s.compliance_checklist).toBe("active");
    expect(states(steps(a("completed", "bid", "bid"), new Set())).compliance_checklist).toBe("done");
    expect(states(steps(a("completed", "no_bid", "no_bid"), new Set())).draft_documents).toBeUndefined();
  });

  it("marks only the first unfinished step as failed", () => {
    const s = states(steps(a("failed"), new Set(["load_tender"])));
    expect(s.extract_requirements).toBe("failed");
    expect(s.validate_citations).toBe("pending");
  });

  it("doesn't guess which step failed when no events were seen", () => {
    expect(Object.values(states(steps(a("failed"), new Set())))).not.toContain("failed");
  });
});

describe("the PDF download step", () => {
  it("appears only when the run downloads the PDF, and holds the graph back until done", () => {
    expect(steps(a("running"), new Set()).some((s) => s.key === "fetch_document")).toBe(false);

    const downloading = states(steps(a("running"), new Set(), new Set(["fetch_document"])));
    expect(downloading.fetch_document).toBe("active");
    expect(downloading.load_tender).toBe("pending");

    const read = states(steps(a("running"), new Set(["fetch_document"]), new Set(["fetch_document"])));
    expect(read.fetch_document).toBe("done");
    expect(read.load_tender).toBe("active");
  });

  it("shows a failed download on that step", () => {
    const s = states(steps(a("failed"), new Set(), new Set(["fetch_document"])));
    expect(s.fetch_document).toBe("failed");
    expect(s.load_tender).toBe("pending");
  });
});

describe("eligibility rows", () => {
  const req = (id: string, over: Partial<Requirement> = {}): Requirement => ({
    id,
    category: "financial",
    text: `rule ${id}`,
    mandatory: true,
    source_document_id: "d1",
    source_page: 1,
    source_quote: "q",
    ...over,
  });

  it("joins checks to rules, and lists replaced rules apart", () => {
    const { rows, replaced } = eligibilityRows(
      [req("R1"), req("R2", { superseded_by: "R3", superseded_reason: "Corrigendum 1" }), req("R3", { conflicts_with: ["R4"] }), req("R4")],
      [{ requirement_id: "R1", checker: "financial", status: "met", reason: "ok" }],
    );
    expect(rows.map((r) => r.req.id)).toEqual(["R1", "R3", "R4"]);
    expect(rows[0].check?.status).toBe("met");
    expect(rows[1].check).toBeUndefined();
    expect(rows[1].conflicts).toEqual(["R4"]);
    expect(replaced.map((r) => r.id)).toEqual(["R2"]);
  });

  it("lists either/or options the company doesn't need apart from replaced rules", () => {
    const { rows, replaced, setAside } = eligibilityRows(
      [
        req("R1", { alternative_group: "experience", superseded_by: "R2", superseded_reason: "Alternative to R2" }),
        req("R2", { alternative_group: "Experience " }),
        req("R3", { superseded_by: "R4" }),
        req("R4"),
      ],
      [{ requirement_id: "R1", checker: "experience", status: "not_met", reason: "too few" }],
    );
    expect(rows.map((r) => r.req.id)).toEqual(["R2", "R4"]);
    expect(setAside.map((s) => s.req.id)).toEqual(["R1"]);
    expect(setAside[0].check?.status).toBe("not_met");
    expect(replaced.map((r) => r.id)).toEqual(["R3"]);
  });
});

it("names the enterprise categories a rule is waived for", () => {
  expect(waiverLabel(["micro", "small"])).toBe("micro and small");
  expect(waiverLabel(["micro"])).toBe("micro");
  expect(waiverLabel([])).toBeNull();
});

it("sorts risks most severe first, keeping the agent's order within a level", () => {
  const k = (id: string, severity: Risk["severity"]) =>
    ({ id, severity, clause: id, explanation: "", source_document_id: null, source_page: 1, source_quote: "" }) as Risk;
  expect(sortRisks([k("K1", "low"), k("K2", "high"), k("K3", "medium"), k("K4", "high")]).map((r) => r.id)).toEqual([
    "K2",
    "K4",
    "K3",
    "K1",
  ]);
});
