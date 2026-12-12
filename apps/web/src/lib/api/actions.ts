/**
 * What the screens' buttons do, called from the browser: start an analysis,
 * upload a tender PDF and wait for it to be read, ask a question, decide.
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

/** What a 409 means differs per call, so each call says it. */
function explain(status: number, detail: unknown, conflict?: string): string {
  if (status === 409 && conflict) return conflict;
  if (status === 503) return "The task queue isn't running, so the analysis can't start (make up).";
  if (status === 413) return "That file is too large to upload.";
  if (status === 415) return "That file isn't a PDF.";
  if (typeof detail === "string") return detail;
  return `The API returned an error (${status}).`;
}

async function call<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
  conflict?: string,
): Promise<T> {
  let result;
  try {
    result = await run();
  } catch {
    throw new ActionError("Couldn't reach the TenderScout API. Is it running?");
  }
  if (result.data === undefined) {
    const detail = (result.error as { detail?: unknown } | undefined)?.detail;
    throw new ActionError(explain(result.response.status, detail, conflict));
  }
  return result.data;
}

/** Starts a bid analysis and returns its id (the API answers 202 and runs it on the worker). */
export async function startAnalysis(
  tenderId: string,
  companyId: string,
  client: Client = browserApi,
): Promise<string> {
  // On 409 the API says why (no PDF yet / still being read / unreadable).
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
 * Attaches the tender document to a tender found on a portal without its PDF
 * (it's often behind a login, so the person downloads it themselves).
 */
export async function attachTenderPdf(tenderId: string, file: File, client: Client = browserApi) {
  return call(() =>
    client.POST("/tenders/{tender_id}/documents", {
      params: { path: { tender_id: tenderId } },
      // "main": the API's default kind here is "corrigendum", for amendments.
      body: { file: file as unknown as string, kind: "main" },
      bodySerializer: (body) => {
        const form = new FormData();
        form.append("file", body.file as unknown as Blob);
        form.append("kind", body.kind ?? "main");
        return form;
      },
    }),
  );
}

/** After an upload: wait until the PDF is read, then start the analysis. */
export async function analyseUploaded(
  up: { tender_id: string; document_id: string; parse_status: string },
  companyId: string,
  progress: { onReading?: () => void; onStarting?: () => void } = {},
  client: Client = browserApi,
): Promise<string> {
  if (up.parse_status !== "parsed") {
    progress.onReading?.();
    await waitUntilParsed(up.tender_id, up.document_id, { client });
  }
  progress.onStarting?.();
  return startAnalysis(up.tender_id, companyId, client);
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

export async function getAnalysis(analysisId: string, client: Client = browserApi) {
  return call(() =>
    client.GET("/analyses/{analysis_id}", { params: { path: { analysis_id: analysisId } } }),
  );
}

// Questions and decisions are accepted only while the analysis waits for a
// person; the API answers 409 otherwise (e.g. a second click, another tab).
const NOT_WAITING = "The analysis isn't waiting for you right now. Reload to see where it is.";

export async function askQuestion(
  analysisId: string,
  question: string,
  askedBy: string | null,
  client: Client = browserApi,
) {
  return call(
    () =>
      client.POST("/analyses/{analysis_id}/questions", {
        params: { path: { analysis_id: analysisId } },
        body: { question, asked_by: askedBy },
      }),
    NOT_WAITING,
  );
}

export async function submitDecision(
  analysisId: string,
  decision: "bid" | "no_bid",
  decidedBy: string,
  note: string | null,
  client: Client = browserApi,
) {
  return call(
    () =>
      client.POST("/analyses/{analysis_id}/decision", {
        params: { path: { analysis_id: analysisId } },
        body: { decision, decided_by: decidedBy, note },
      }),
    NOT_WAITING,
  );
}
