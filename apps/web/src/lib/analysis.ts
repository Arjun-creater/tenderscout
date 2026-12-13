/**
 * The analysis screen's logic, kept pure for unit tests (analysis.test.ts):
 * typed views of the stored results, the agent-step list, the eligibility
 * rows, and how live events change what's shown.
 */
import type { AnalysisView } from "./api/types";

// The API stores the graph's results as JSON (apps/api/routes/analyses.py);
// their shapes are the Pydantic models in agents/state.py.

export interface Requirement {
  id: string;
  category: string;
  text: string;
  mandatory: boolean;
  from_corrigendum?: boolean;
  source_document_id: string | null;
  source_page: number;
  source_quote: string;
  citation_verified?: boolean | null;
  /** "ocr_fuzzy": matched a scanned page's OCR text closely, not word for word. */
  citation_match?: "exact" | "ocr_fuzzy" | null;
  citation_similarity?: number | null;
  conflict_label?: string | null;
  superseded_by?: string | null;
  superseded_reason?: string | null;
  conflicts_with?: string[];
  /** Same label on each option of an either/or rule: only one is needed. */
  alternative_group?: string | null;
  /** Enterprise categories exempt from this rule with a Udyam registration. */
  waived_for?: string[];
}

export interface CheckResult {
  requirement_id: string;
  checker: string;
  status: string;
  reason: string;
}

export interface Risk {
  id: string;
  severity: "high" | "medium" | "low";
  clause: string;
  explanation: string;
  source_document_id: string | null;
  source_page: number;
  source_quote: string;
  citation_verified?: boolean | null;
}

export interface QACitation {
  source_document_id: string | null;
  source_page: number;
  source_quote: string;
  citation_verified?: boolean | null;
}

export interface QAItem {
  question_id: string;
  question: string;
  found: boolean;
  answer: string;
  citations: QACitation[];
  note?: string | null;
}

export interface ChecklistItem {
  id: string;
  kind: string;
  item: string;
  status: string;
  action?: string | null;
  source_page?: number | null;
}

export interface Draft {
  kind: string;
  title: string;
  body: string;
  placeholders: string[];
  unsupported_facts?: string[];
  compliance_issues?: string[];
}

export interface MissingDocument {
  doc_type: string;
  requirement_id: string;
  reason: string;
}

/** The stored JSON lists, typed. One cast, here, at the boundary. */
export function results(a: AnalysisView) {
  const as = <T>(v: unknown) => v as T[];
  return {
    requirements: as<Requirement>(a.requirements),
    checks: as<CheckResult>(a.check_results),
    risks: as<Risk>(a.risks),
    qa: as<QAItem>(a.qa),
    checklist: as<ChecklistItem>(a.checklist),
    drafts: as<Draft>(a.drafts),
    missing: as<MissingDocument>(a.missing_documents),
  };
}

// ---------------------------------------------------------------- phases

export type Phase = "queued" | "analysing" | "deciding" | "answering" | "drafting" | "done" | "failed";

/** What the analysis is doing now, from its stored status, recommendation and decision. */
export function phase(a: Pick<AnalysisView, "status" | "recommendation" | "decision">): Phase {
  switch (a.status) {
    case "pending":
      return a.recommendation == null ? "queued" : a.decision ? "drafting" : "answering";
    case "running":
      // Running again after the first pass: a question or a decision resumed the graph.
      if (a.recommendation == null) return "analysing";
      return a.decision ? "drafting" : "answering";
    case "awaiting_decision":
      return "deciding";
    case "completed":
      return "done";
    default:
      return "failed";
  }
}

export const isLive = (p: Phase) => p === "queued" || p === "analysing" || p === "answering" || p === "drafting";

// ---------------------------------------------------------------- steps

export type StepState = "done" | "active" | "waiting" | "pending" | "failed";

export interface Step {
  key: string;
  label: string;
  state: StepState;
  /** One of the four checks that run at the same time (LangGraph fan-out). */
  parallel?: boolean;
}

/** The bid graph's nodes (agents/bid_graph.py), as a person would name them. */
const ANALYSIS_STEPS: Array<Omit<Step, "state">> = [
  { key: "load_tender", label: "Read the tender" },
  { key: "extract_requirements", label: "Extract eligibility rules" },
  { key: "validate_citations", label: "Verify every quote against the PDF" },
  { key: "reconcile_requirements", label: "Apply corrigenda, find contradictions" },
  { key: "financial_checker", label: "Turnover and net worth", parallel: true },
  { key: "experience_checker", label: "Past projects", parallel: true },
  { key: "certificate_checker", label: "Certificates and documents", parallel: true },
  { key: "risk_analyzer", label: "Risky clauses", parallel: true },
  { key: "aggregator", label: "Score and recommend" },
];

/**
 * The step list with each step's state. `seen` is the set of nodes the live
 * stream has reported finished; once a run settles, the stored status says
 * the rest (so a page opened after the run needs no events).
 */
/** The worker's first step when the tender had no PDF (apps/worker/tasks/analysis.py). */
export const FETCH_STEP = "fetch_document";

export function steps(
  a: Pick<AnalysisView, "status" | "recommendation" | "decision">,
  seen: ReadonlySet<string>,
  started: ReadonlySet<string> = new Set(),
): Step[] {
  const p = phase(a);
  // Shown only when this run had to download the tender PDF (known from the stream).
  const fetch: Step[] =
    seen.has(FETCH_STEP) || started.has(FETCH_STEP)
      ? [
          {
            key: FETCH_STEP,
            label: "Download and read the tender PDF",
            state: seen.has(FETCH_STEP) || a.recommendation != null ? "done" : p === "failed" ? "failed" : "active",
          },
        ]
      : [];
  const firstPassDone = a.recommendation != null;

  const main: Step[] = ANALYSIS_STEPS.map((s) => ({ ...s, state: "pending" }));
  const fetching = fetch[0] !== undefined && fetch[0].state !== "done";
  if (firstPassDone) {
    for (const s of main) s.state = "done";
  } else {
    for (const s of main) if (seen.has(s.key)) s.state = "done";
    // A failed run opened afterwards has no events, so which step failed is
    // unknown: mark one only if the stream showed how far the run got.
    const knowsWhere = p !== "failed" || seen.size > 0;
    if ((p === "queued" || p === "analysing" || p === "failed") && knowsWhere && !fetching) {
      // What can run now: the next sequential step, or all four checks at once.
      const next = main.find((s) => s.state !== "done");
      if (next) {
        const running = next.parallel
          ? main.filter((s) => s.parallel && s.state !== "done")
          : [next];
        for (const s of running) s.state = p === "failed" ? "failed" : "active";
        if (p === "failed") {
          // Only the first unfinished step failed; the rest never ran.
          for (const s of running.slice(1)) s.state = "pending";
        }
      }
    }
  }

  const decisionStep: Step = {
    key: "human_decision",
    label: a.decision ? `You decided: ${a.decision === "bid" ? "bid" : "no bid"}` : "Your decision",
    state: a.decision ? "done" : p === "deciding" ? "waiting" : "pending",
  };
  if (p === "answering") {
    decisionStep.label = "Answering your question";
    decisionStep.state = "active";
  }
  const out = [...fetch, ...main, decisionStep];

  if (a.decision === "bid") {
    for (const [key, label] of [
      ["draft_documents", "Draft the bid documents"],
      ["compliance_checklist", "Build the compliance checklist"],
    ] as const) {
      const state: StepState =
        p === "done" || seen.has(key) ? "done" : p === "failed" ? "failed" : "active";
      out.push({ key, label, state });
    }
  }
  return out;
}

// ---------------------------------------------------------------- eligibility

export interface EligibilityRow {
  req: Requirement;
  check?: CheckResult;
  /** Other requirement ids that state the same rule differently. */
  conflicts: string[];
}

/**
 * One row per requirement still in force. Requirements a corrigendum
 * replaced, and options of an either/or rule the company doesn't need
 * (another option is met better), are listed separately with the reason:
 * hiding them would make the agent's work impossible to check.
 */
export function eligibilityRows(reqs: Requirement[], checks: CheckResult[]) {
  const byReq = new Map(checks.map((c) => [c.requirement_id, c]));
  const groupOf = new Map(reqs.map((r) => [r.id, r.alternative_group?.trim().toLowerCase() || null]));
  const rows: EligibilityRow[] = [];
  const replaced: Requirement[] = [];
  const setAside: { req: Requirement; check?: CheckResult }[] = [];
  for (const req of reqs) {
    const group = groupOf.get(req.id);
    if (req.superseded_by && group && groupOf.get(req.superseded_by) === group) {
      setAside.push({ req, check: byReq.get(req.id) });
    } else if (req.superseded_by) replaced.push(req);
    else rows.push({ req, check: byReq.get(req.id), conflicts: req.conflicts_with ?? [] });
  }
  return { rows, replaced, setAside };
}

/** "micro and small" for a waiver note. */
export function waiverLabel(categories: string[] | undefined): string | null {
  if (!categories?.length) return null;
  return categories.length === 1 ? categories[0] : `${categories.slice(0, -1).join(", ")} and ${categories.at(-1)}`;
}

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 } as const;

/** Most severe first; ties keep the agent's order. */
export function sortRisks(risks: Risk[]): Risk[] {
  return [...risks].sort((x, y) => SEVERITY_ORDER[x.severity] - SEVERITY_ORDER[y.severity]);
}
