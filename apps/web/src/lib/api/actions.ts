/**
 * What the dashboard's buttons do, called from the browser: start an
 * analysis, upload a tender PDF and wait for it to be read.
 *
 * Each takes the client as a parameter (the browser client by default) so the
 * tests can hand in one with a fake fetch, and turns API errors into a
 * sentence a person can act on.
 */
import { browserApi } from "./browser";

type Client = typeof browserApi;

export class ActionError extends Error {
  name = "ActionError";
}

function explain(status: number, detail: unknown): string {
  if (status === 409) {
    return "This tender's PDF is still being read. Try again in a minute.";
  }
  if (status === 503) return "The task queue isn't running, so the analysis can't start (make up).";
  if (status === 413) return "That file is too large to upload.";
  if (status === 415) return "That file isn't a PDF.";
  if (typeof detail === "string") return detail;
  return `The API returned an error (${status}).`;
}

async function call<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result;
  try {
    result = await run();
  } catch {
    throw new ActionError("Couldn't reach the TenderScout API. Is it running?");
  }
  if (result.data === undefined) {
    const detail = (result.error as { detail?: unknown } | undefined)?.detail;
    throw new ActionError(explain(result.response.status, detail));
  }
  return result.data;
}

/** Starts a bid analysis and returns its id (the API answers 202 and runs it on the worker). */
export async function startAnalysis(
  tenderId: string,
  companyId: string,
  client: Client = browserApi,
): Promise<string> {
  const accepted = await call(() =>
    client.POST("/analyses", { body: { tender_id: tenderId, company_id: companyId } }),
  );
  return accepted.analysis_id;
}

export async function uploadTender(file: File, client: Client = browserApi) {
  return call(() =>
    client.POST("/tenders/upload", {
      // The generated type says string (OpenAPI's "binary"); the request is multipart.
      body: { file: file as unknown as string },
      bodySerializer: (body) => {
        const form = new FormData();
        form.append("file", body.file as unknown as Blob);
        return form;
      },
    }),
  );
}

/**
 * Polls until the worker has parsed the document. Parsing a typical tender
 * takes seconds; OCR of a scanned one can take a few minutes, hence the long
 * default timeout.
 */
export async function waitUntilParsed(
  tenderId: string,
  documentId: string,
  {
    client = browserApi,
    intervalMs = 2000,
    timeoutMs = 5 * 60_000,
    sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms)),
  }: { client?: Client; intervalMs?: number; timeoutMs?: number; sleep?: (ms: number) => Promise<void> } = {},
): Promise<void> {
  for (let waited = 0; ; waited += intervalMs) {
    const doc = await call(() =>
      client.GET("/tenders/{tender_id}/documents/{document_id}", {
        params: { path: { tender_id: tenderId, document_id: documentId } },
      }),
    );
    if (doc.parse_status === "parsed") return;
    if (doc.parse_status === "failed") {
      throw new ActionError(`Couldn't read the PDF: ${doc.parse_error ?? "unknown error"}.`);
    }
    if (waited >= timeoutMs) {
      throw new ActionError("The PDF is taking a long time to read. Check the worker (make logs).");
    }
    await sleep(intervalMs);
  }
}
