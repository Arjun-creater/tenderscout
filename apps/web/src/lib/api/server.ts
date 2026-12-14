/**
 * The API client for Server Components and Server Actions. It reads API_URL,
 * a server-only variable: inside Docker the API is http://api:8000, which a
 * browser can't reach (the browser calls /api on this origin, ./browser.ts).
 *
 * Every request carries the logged-in user's session token from the cookie,
 * as a Bearer header.
 *
 * Requests are not cached (company data changes as agents work); pages wrap
 * the components that call this in <Suspense> so the shell renders at once.
 */
import createClient from "openapi-fetch";
import { redirect } from "next/navigation";
import { connection } from "next/server";
import { cache } from "react";
import { sessionToken } from "../session";
import type { paths } from "../api-schema";
import { ApiError, unwrap } from "./errors";

export const api = createClient<paths>({
  baseUrl: process.env.API_URL ?? "http://localhost:8000",
});

api.use({
  async onRequest({ request }) {
    const token = await sessionToken();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
});

/**
 * The logged-in user and their company. React's cache() makes it one API
 * call per request, however many components ask.
 *
 * No valid session (never logged in, logged out elsewhere, expired): go to
 * the login page. proxy.ts already sends people without a cookie there; this
 * catches a cookie the API no longer accepts.
 */
export const currentUser = cache(async () => {
  // Who's logged in is only known per request. Saying so first keeps Next from
  // trying to prerender pages at build time (e.g. /about, whose sidebar shows
  // the company), where there's no user and no API to ask.
  await connection();
  const { data, response } = await api.GET("/auth/me");
  if (response.status === 401 || !data) redirect("/login");
  return data;
});

/** Whose data to show: the logged-in user's company. */
export const currentCompanyId = cache(async (): Promise<string | null> => (await currentUser()).company_id);

/**
 * The company profile. React's cache() dedupes calls within one request, so
 * the sidebar and the page can both ask for it and the API is called once.
 */
export const getCompany = cache(async (id: string) =>
  unwrap(await api.GET("/companies/{company_id}", { params: { path: { company_id: id } } })),
);

export { ApiError, unwrap };
