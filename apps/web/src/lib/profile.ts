/**
 * The profile page's form logic, pure for unit tests (profile.test.ts):
 * parsing what people type into what the API stores.
 */

import type { CompanyUpdate, CompanyView } from "./api/types";
import { GSTIN_RE, PAN_RE, UDYAM_RE, panInGstin, validFinancialYear } from "./india";

const LAKH = 100_000;

/** "CCTV, access control,, CCTV" → ["CCTV", "access control"]: trimmed, no blanks, no repeats. */
export function parseList(text: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const raw of text.split(/[,\n]/)) {
    const item = raw.trim().replace(/\s+/g, " ");
    const key = item.toLowerCase();
    if (item && !seen.has(key)) {
      seen.add(key);
      out.push(item);
    }
  }
  return out;
}

/** Rupees (as the API sends them, a decimal string) → lakh, for the form. "" if unset. */
export function toLakh(rupees: string | number | null | undefined): string {
  if (rupees == null || rupees === "") return "";
  const lakh = Number(rupees) / LAKH;
  return Number.isInteger(lakh) ? String(lakh) : String(Number(lakh.toFixed(2)));
}

/**
 * Lakh typed in the form → whole rupees for the API. Blank means "no limit"
 * (null). Throws a message for the form if it isn't a sensible amount.
 */
export function fromLakh(text: string, field: string): number | null {
  const t = text.trim().replace(/,/g, "");
  if (t === "") return null;
  const n = Number(t);
  if (!Number.isFinite(n) || n < 0) throw new Error(`${field}: enter an amount in lakh, like 20 or 2.5.`);
  return Math.round(n * LAKH);
}

export interface PreferencesForm {
  sectors: string;
  keywords: string;
  states: string;
  minLakh: string;
  maxLakh: string;
}

export interface PreferencesPatch {
  sectors?: string[];
  keywords?: string[];
  operating_states?: string[];
  min_tender_value?: number | null;
  max_tender_value?: number | null;
}

/**
 * What to send for the "What to look for" form: only the fields that changed
 * (PATCH semantics), checked first so the API's 422 is a last resort.
 */
export function preferencesPatch(
  form: PreferencesForm,
  current: {
    sectors: string[];
    keywords: string[];
    operating_states: string[];
    min_tender_value?: string | null;
    max_tender_value?: string | null;
  },
): PreferencesPatch {
  const min = fromLakh(form.minLakh, "Smallest tender");
  const max = fromLakh(form.maxLakh, "Largest tender");
  if (min !== null && max !== null && min > max) {
    throw new Error("The smallest tender value can't be more than the largest.");
  }
  const sectors = parseList(form.sectors);
  if (sectors.length === 0) throw new Error("Add at least one sector: matching starts from it.");

  const patch: PreferencesPatch = {};
  const same = (a: string[], b: string[]) => a.join("\u0000") === b.join("\u0000");
  if (!same(sectors, current.sectors)) patch.sectors = sectors;
  const keywords = parseList(form.keywords);
  if (!same(keywords, current.keywords)) patch.keywords = keywords;
  const states = parseList(form.states);
  if (!same(states, current.operating_states)) patch.operating_states = states;
  const rupees = (v: string | null | undefined) => (v == null ? null : Math.round(Number(v)));
  if (min !== rupees(current.min_tender_value)) patch.min_tender_value = min;
  if (max !== rupees(current.max_tender_value)) patch.max_tender_value = max;
  return patch;
}

// --- business details -------------------------------------------------------------------

export interface TurnoverRow {
  financial_year: string;
  lakh: string;
}

export interface BusinessForm {
  gstin: string;
  pan: string;
  udyam_no: string;
  msme_category: string; // "" | micro | small | medium
  state: string;
  founded_year: string;
  net_worth_lakh: string;
  turnover: TurnoverRow[];
  contact_name: string;
  notify_email: string;
}

export function businessForm(c: CompanyView): BusinessForm {
  return {
    gstin: c.gstin ?? "",
    pan: c.pan ?? "",
    udyam_no: c.udyam_no ?? "",
    msme_category: c.msme_category ?? "",
    state: c.state ?? "",
    founded_year: c.founded_year ? String(c.founded_year) : "",
    net_worth_lakh: toLakh(c.net_worth),
    turnover: c.annual_turnover.map((t) => ({ financial_year: t.financial_year, lakh: toLakh(t.turnover) })),
    contact_name: c.contact_name ?? "",
    notify_email: c.notify_email ?? "",
  };
}

/**
 * The fields that changed, ready for PATCH /companies/{id}, or an Error that
 * says which field is wrong and how to write it. Text is trimmed and
 * identity numbers upper-cased first. An empty field clears the value.
 */
export function businessPatch(before: BusinessForm, form: BusinessForm, thisYear: number): CompanyUpdate {
  const up = (v: string) => v.trim().toUpperCase();
  const gstin = up(form.gstin);
  const pan = up(form.pan);
  const udyam = up(form.udyam_no);
  if (gstin && !GSTIN_RE.test(gstin)) throw new Error("GSTIN: 15 characters, like 07ABCDE1234F1Z5.");
  if (pan && !PAN_RE.test(pan)) throw new Error("PAN: 10 characters, like ABCDE1234F.");
  if (gstin && pan && panInGstin(gstin) !== pan) throw new Error("PAN: it must match characters 3 to 12 of the GSTIN.");
  if (udyam && !UDYAM_RE.test(udyam)) throw new Error("Udyam number: like UDYAM-DL-07-0012345.");

  const founded = form.founded_year.trim();
  const year = founded ? Number(founded) : null;
  if (year !== null && (!Number.isInteger(year) || year < 1850 || year > thisYear)) {
    throw new Error("Founded: enter a year like 2011.");
  }

  const worth = form.net_worth_lakh.trim();
  const worthN = Number(worth);
  if (worth && !Number.isFinite(worthN)) throw new Error("Net worth: enter an amount in lakh, like 45 or -3.5.");

  const seen = new Set<string>();
  const turnover = form.turnover
    .filter((r) => r.financial_year.trim() || r.lakh.trim())
    .map((r) => {
      const fy = r.financial_year.trim();
      if (!validFinancialYear(fy)) throw new Error(`Turnover: "${fy || "(blank)"}" isn't a financial year like 2024-25.`);
      if (seen.has(fy)) throw new Error(`Turnover: ${fy} is listed twice.`);
      seen.add(fy);
      const rupees = fromLakh(r.lakh, `Turnover ${fy}`);
      if (rupees === null) throw new Error(`Turnover ${fy}: enter an amount in lakh, or remove the row.`);
      return { financial_year: fy, turnover: rupees };
    });

  const next: Record<string, unknown> = {
    gstin,
    pan,
    udyam_no: udyam,
    msme_category: form.msme_category || null,
    state: form.state || null,
    founded_year: year,
    net_worth: worth ? Math.round(worthN * LAKH) : null,
    contact_name: form.contact_name.trim() || null,
    notify_email: form.notify_email.trim() || null,
  };
  const prev: Record<string, unknown> = {
    gstin: before.gstin,
    pan: before.pan,
    udyam_no: before.udyam_no,
    msme_category: before.msme_category || null,
    state: before.state || null,
    founded_year: before.founded_year ? Number(before.founded_year) : null,
    net_worth: before.net_worth_lakh ? Math.round(Number(before.net_worth_lakh) * LAKH) : null,
    contact_name: before.contact_name || null,
    notify_email: before.notify_email || null,
  };
  const patch: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(next)) if (v !== prev[k]) patch[k] = v;

  const key = (rows: Array<{ financial_year: string; turnover: number }>) =>
    JSON.stringify([...rows].sort((a, b) => a.financial_year.localeCompare(b.financial_year)));
  const beforeRows = before.turnover.map((r) => ({
    financial_year: r.financial_year,
    turnover: Math.round(Number(r.lakh) * LAKH),
  }));
  if (key(turnover) !== key(beforeRows)) patch.annual_turnover = turnover;
  return patch as CompanyUpdate;
}
