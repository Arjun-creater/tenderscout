/**
 * Indian identity-number formats and the list of states, for the company
 * profile form. The API checks the same rules (apps/api/india.py) and a
 * backend test keeps the two state lists equal.
 */

// 28 states and 8 union territories, as named in tender documents.
export const STATES = [
  "Andhra Pradesh",
  "Arunachal Pradesh",
  "Assam",
  "Bihar",
  "Chhattisgarh",
  "Goa",
  "Gujarat",
  "Haryana",
  "Himachal Pradesh",
  "Jharkhand",
  "Karnataka",
  "Kerala",
  "Madhya Pradesh",
  "Maharashtra",
  "Manipur",
  "Meghalaya",
  "Mizoram",
  "Nagaland",
  "Odisha",
  "Punjab",
  "Rajasthan",
  "Sikkim",
  "Tamil Nadu",
  "Telangana",
  "Tripura",
  "Uttar Pradesh",
  "Uttarakhand",
  "West Bengal",
  "Andaman and Nicobar Islands",
  "Chandigarh",
  "Dadra and Nagar Haveli and Daman and Diu",
  "Delhi",
  "Jammu and Kashmir",
  "Ladakh",
  "Lakshadweep",
  "Puducherry",
];

export const GSTIN_RE = /^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
export const PAN_RE = /^[A-Z]{5}\d{4}[A-Z]$/;
export const UDYAM_RE = /^UDYAM-[A-Z]{2}-\d{2}-\d{7}$/;

/** The PAN inside a GSTIN (characters 3 to 12). */
export const panInGstin = (gstin: string) => gstin.slice(2, 12);

/** "2024-25" for the financial year that started in April `start`. */
export function fyLabel(start: number): string {
  return `${start}-${String((start + 1) % 100).padStart(2, "0")}`;
}

export function validFinancialYear(fy: string): boolean {
  const m = /^(\d{4})-(\d{2})$/.exec(fy);
  return !!m && (Number(m[1]) + 1) % 100 === Number(m[2]) && Number(m[1]) >= 1990;
}

/**
 * The last complete financial year on `today` (Indian FYs run April to
 * March): what a new turnover row suggests. On 13 Dec 2026 that's 2025-26.
 */
export function lastCompleteFinancialYear(today: Date): string {
  const startOfCurrent = today.getMonth() >= 3 ? today.getFullYear() : today.getFullYear() - 1;
  return fyLabel(startOfCurrent - 1);
}
