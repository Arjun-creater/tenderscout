/** The API client for Client Components (buttons, forms, the live SSE stream). */
import createClient from "openapi-fetch";
import type { paths } from "../api-schema";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const browserApi = createClient<paths>({ baseUrl: API_BASE });

/** A tender PDF opened at a page: browsers' PDF viewers honour #page=N. */
export function pdfPageUrl(tenderId: string, documentId: string, page: number): string {
  return `${API_BASE}/tenders/${tenderId}/documents/${documentId}/file#page=${page}`;
}

/** A company document (certificate etc.), served through the API. */
export function companyDocumentUrl(companyId: string, documentId: string): string {
  return `${API_BASE}/companies/${companyId}/documents/${documentId}/file`;
}
