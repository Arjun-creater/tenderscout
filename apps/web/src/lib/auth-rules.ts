/**
 * Form rules shared by the browser (instant feedback) and the server actions.
 * The API checks the same rules again (apps/api/accounts.py): it is the one
 * that counts.
 */

export const PASSWORD_RULE = "At least 8 characters, with a number.";

export function passwordProblem(password: string): string | null {
  return password.length < 8 || password.length > 128 || !/\d/.test(password) ? PASSWORD_RULE : null;
}

const FIELD_LABELS: Record<string, string> = {
  full_name: "Full name",
  mobile: "Mobile number",
  email: "Work email",
  company_name: "Company name",
  password: "Password",
  token: "Reset link",
};

const FIELD_HELP: Record<string, string> = {
  mobile: "Enter a 10-digit Indian mobile number.",
  email: "Enter a valid email address.",
  token: "This reset link is incomplete. Open the link from the email again.",
};

/** A sentence a person can act on, from an API error response. */
export function authErrorMessage(status: number, error: unknown): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (status === 422 && Array.isArray(detail) && detail.length > 0) {
    // FastAPI validation errors: [{loc: ["body", "mobile"], msg: "..."}]
    const field = String((detail[0] as { loc?: unknown[] }).loc?.at(-1) ?? "");
    return FIELD_HELP[field] ?? `Check the ${FIELD_LABELS[field]?.toLowerCase() ?? "form"}.`;
  }
  return "Something went wrong. Try again.";
}
