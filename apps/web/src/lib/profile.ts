/**
 * The profile page's form logic, pure for unit tests (profile.test.ts):
 * parsing what people type into what the API stores.
 */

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
