/** The API client for Client Components (buttons, forms, the live SSE stream). */
import createClient from "openapi-fetch";
import type { paths } from "../api-schema";

// Same origin: next.config.ts rewrites /api/* to the API, so the session
// cookie is sent with each call (see lib/session.ts).
export const API_BASE = "/api";

export const browserApi = createClient<paths>({ baseUrl: API_BASE });

/** A tender PDF opened at a page: browsers' PDF viewers honour #page=N. */
export function pdfPageUrl(tenderId: string, documentId: string, page: number): string {
  return `${API_BASE}/tenders/${tenderId}/documents/${documentId}/file#page=${page}`;
}

/** A company document (certificate etc.), served through the API. */
export function companyDocumentUrl(companyId: string, documentId: string): string {
  return `${API_BASE}/companies/${companyId}/documents/${documentId}/file`;
}
