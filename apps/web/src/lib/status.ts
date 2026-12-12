/**
 * One place that turns every status the API returns into a label and a
 * colour, so "missing document" looks the same on every screen. The API
 * decides the status; this file only chooses how it looks.
 */

export type Tone = "good" | "warn" | "bad" | "neutral" | "accent";

export interface Look {
  label: string;
  tone: Tone;
}

export type CheckStatus = "met" | "not_met" | "missing_doc" | "unclear";

export function checkLook(status: CheckStatus | string | undefined): Look {
  switch (status) {
    case "met":
      return { label: "Met", tone: "good" };
    case "not_met":
      return { label: "Not met", tone: "bad" };
    case "missing_doc":
      return { label: "Missing document", tone: "warn" };
    case "unclear":
      return { label: "Check manually", tone: "neutral" };
    default:
      return { label: "Not checked", tone: "neutral" };
  }
}

export type EligibilityStatus =
  | "not_analysed"
  | "analysing"
  | "failed"
  | "eligible"
  | "missing_docs"
  | "not_eligible"
  | "review";

const ELIGIBILITY_TONE: Record<EligibilityStatus, Tone> = {
  eligible: "good",
  missing_docs: "warn",
  review: "warn",
  not_eligible: "bad",
  failed: "bad",
  analysing: "accent",
  not_analysed: "neutral",
};

/** The API sends the label too (apps/api/presenters.py); only the colour is chosen here. */
export function eligibilityTone(status: EligibilityStatus): Tone {
  return ELIGIBILITY_TONE[status];
}

export type DocStatus = "valid" | "expiring" | "expired" | "no_expiry";

export function documentLook(status: DocStatus, daysLeft?: number | null): Look {
  switch (status) {
    case "expiring":
      return {
        label: daysLeft === 0 ? "Expires today" : `Expires in ${daysLeft} day${daysLeft === 1 ? "" : "s"}`,
        tone: "warn",
      };
    case "expired":
      return { label: "Expired", tone: "bad" };
    default:
      return { label: "Valid", tone: "good" };
  }
}

export const MISSING_DOCUMENT: Look = { label: "Missing", tone: "bad" };

export type Severity = "high" | "medium" | "low";

export function severityLabel(severity: Severity): string {
  return severity.charAt(0).toUpperCase() + severity.slice(1);
}

export type Recommendation = "bid" | "no_bid" | "needs_review";

export function recommendationLook(rec: Recommendation | null | undefined): Look {
  switch (rec) {
    case "bid":
      return { label: "Bid", tone: "good" };
    case "no_bid":
      return { label: "No bid", tone: "bad" };
    case "needs_review":
      return { label: "Needs review", tone: "warn" };
    default:
      return { label: "Pending", tone: "neutral" };
  }
}

/**
 * Where a bid analysis stands, for "My bids": the agent's progress first,
 * then the human decision once one is recorded (the person decides, not the agent).
 */
export function analysisStateLook(a: { status: string; decision?: string | null }): Look {
  if (a.decision === "bid") return { label: "Bidding", tone: "good" };
  if (a.decision === "no_bid") return { label: "Not bidding", tone: "neutral" };
  switch (a.status) {
    case "pending":
    case "running":
      return { label: "Analysing…", tone: "accent" };
    case "awaiting_decision":
      return { label: "Your decision", tone: "warn" };
    case "failed":
      return { label: "Analysis failed", tone: "bad" };
    default:
      return { label: "Done", tone: "neutral" };
  }
}

/** A compliance-checklist item, after a decision to bid. */
export function checklistLook(status: string): Look {
  switch (status) {
    case "ready":
      return { label: "Ready", tone: "good" };
    case "action_needed":
      return { label: "Action needed", tone: "warn" };
    case "blocker":
      return { label: "Blocker", tone: "bad" };
    default:
      return { label: "Check manually", tone: "neutral" };
  }
}

const CATEGORY_LABEL: Record<string, string> = {
  financial: "Financial",
  experience: "Experience",
  certificate: "Certificate",
  technical: "Technical",
  other: "Other",
};

export function categoryLabel(category: string): string {
  return CATEGORY_LABEL[category] ?? category;
}

const DOC_TYPE_LABEL: Record<string, string> = {
  gst: "GST registration",
  pan: "PAN card",
  udyam: "Udyam registration",
  iso: "ISO certificate",
  incorporation: "Certificate of incorporation",
  audited_financials: "Audited financial statements",
  itr: "Income tax returns",
  experience_cert: "Experience certificate",
  oem_authorization: "OEM authorisation letter",
  other: "Other document",
};

export function docTypeLabel(docType: string): string {
  return DOC_TYPE_LABEL[docType] ?? docType;
}
