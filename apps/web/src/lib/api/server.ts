/**
 * The API client for Server Components. It reads API_URL, a server-only
 * variable: inside Docker the API is http://api:8000, which a browser can't
 * reach, so the browser uses NEXT_PUBLIC_API_URL instead (./browser.ts).
 *
 * Requests are not cached (company data changes as agents work); pages wrap
 * the components that call this in <Suspense> so the shell renders at once.
 */
import createClient from "openapi-fetch";
import type { paths } from "../api-schema";
import { ApiError, unwrap } from "./errors";

export const api = createClient<paths>({
  baseUrl: process.env.API_URL ?? "http://localhost:8000",
});

export class NoCompanyError extends Error {
  constructor() {
    super("No company profile yet. Run `make seed` for the demo company.");
    this.name = "NoCompanyError";
  }
}

/**
 * Whose data to show. Until Phase 8 adds accounts: COMPANY_ID if set,
 * otherwise the first company (the demo company after `make seed`).
 */
export async function currentCompanyId(): Promise<string> {
  if (process.env.COMPANY_ID) return process.env.COMPANY_ID;
  const companies = unwrap(await api.GET("/companies"));
  if (companies.length === 0) throw new NoCompanyError();
  return companies[0].id;
}

export { ApiError, unwrap };
