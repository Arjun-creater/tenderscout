/**
 * The API client for Server Components. It reads API_URL, a server-only
 * variable: inside Docker the API is http://api:8000, which a browser can't
 * reach, so the browser uses NEXT_PUBLIC_API_URL instead (./browser.ts).
 *
 * Requests are not cached (company data changes as agents work); pages wrap
 * the components that call this in <Suspense> so the shell renders at once.
 */
import createClient from "openapi-fetch";
import { cache } from "react";
import type { paths } from "../api-schema";
import { ApiError, unwrap } from "./errors";

export const api = createClient<paths>({
  baseUrl: process.env.API_URL ?? "http://localhost:8000",
});

/**
 * Whose data to show. Until Phase 8 adds accounts: COMPANY_ID if set,
 * otherwise the first company (the demo company after `make seed`).
 *
 * Returns null when there is no company yet, and pages render <NoCompany />.
 * (Not a thrown error: production builds replace a Server Component's error
 * message with a digest, so error.tsx couldn't tell this case from "API down".)
 */
export const currentCompanyId = cache(async (): Promise<string | null> => {
  if (process.env.COMPANY_ID) return process.env.COMPANY_ID;
  const companies = unwrap(await api.GET("/companies"));
  return companies[0]?.id ?? null;
});

/**
 * The company profile. React's cache() dedupes calls within one request, so
 * the sidebar and the page can both ask for it and the API is called once.
 */
export const getCompany = cache(async (id: string) =>
  unwrap(await api.GET("/companies/{company_id}", { params: { path: { company_id: id } } })),
);

export { ApiError, unwrap };
