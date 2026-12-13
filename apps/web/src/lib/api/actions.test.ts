// @vitest-environment node
// Node's own fetch, FormData and File: jsdom's File isn't accepted by Node's FormData.
import createClient from "openapi-fetch";
import { describe, expect, it, vi } from "vitest";
import type { paths } from "../api-schema";
import {
  ActionError,
  analyseAnyway,
  analyseUploaded,
  attachTenderPdf,
  deleteDocument,
  deleteTender,
  NotATenderError,
  startAnalysis,
  uploadTender,
  waitUntilParsed,
} from "./actions";

/** A typed client whose fetch answers from a list of canned responses, recording the requests. */
function fakeClient(...responses: Array<[number, unknown]>) {
  const requests: Request[] = [];
  const fetch = vi.fn(async (req: Request) => {
    requests.push(req);
    const [status, body] = responses.shift() ?? [500, { detail: "no more responses" }];
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });
  return { client: createClient<paths>({ baseUrl: "http://api.test", fetch }), requests };
}

const T = "11111111-1111-4111-8111-111111111111";
const C = "22222222-2222-4222-8222-222222222222";
const D = "33333333-3333-4333-8333-333333333333";
const A = "44444444-4444-4444-8444-444444444444";

describe("startAnalysis", () => {
  it("posts the tender and company and returns the new analysis id", async () => {
    const { client, requests } = fakeClient([202, { analysis_id: A, status: "pending", events_url: "/x" }]);
    await expect(startAnalysis(T, C, client)).resolves.toBe(A);
    expect(requests[0].method).toBe("POST");
    expect(new URL(requests[0].url).pathname).toBe("/analyses");
    expect(await requests[0].json()).toEqual({ tender_id: T, company_id: C });
  });

  it("passes on the API's reason a tender can't be analysed yet", async () => {
    const reason = "This tender has no PDF yet: attach the tender document to analyse it.";
    const { client } = fakeClient([409, { detail: reason }]);
    await expect(startAnalysis(T, C, client)).rejects.toThrow(reason);
  });

  it("explains an unreachable API", async () => {
    const client = createClient<paths>({
      baseUrl: "http://api.test",
      fetch: async () => {
        throw new TypeError("Failed to fetch");
      },
    });
    await expect(startAnalysis(T, C, client)).rejects.toThrow(ActionError);
    await expect(startAnalysis(T, C, client)).rejects.toThrow(/Couldn't reach/);
  });
});

describe("uploadTender", () => {
  it("sends the file as multipart form data", async () => {
    const { client, requests } = fakeClient([
      202,
      { tender_id: T, document_id: D, parse_status: "pending", duplicate: false },
    ]);
    const file = new File(["%PDF-1.7"], "tender.pdf", { type: "application/pdf" });
    const up = await uploadTender(file, client);
    expect(up.document_id).toBe(D);
    expect(requests[0].headers.get("content-type")).toMatch(/^multipart\/form-data; boundary=/);
    const sent = (await requests[0].formData()).get("file") as File;
    expect(sent.name).toBe("tender.pdf");
  });
});

describe("waitUntilParsed", () => {
  const status = (parse_status: string, parse_error: string | null = null) =>
    [200, { tender_id: T, document_id: D, parse_status, parse_error, filename: "t.pdf" }] as [number, unknown];
  const sleep = vi.fn(async () => {});

  it("polls until the worker has parsed the PDF", async () => {
    const { client, requests } = fakeClient(status("pending"), status("processing"), status("parsed"));
    await waitUntilParsed(T, D, { client, sleep });
    expect(requests).toHaveLength(3);
  });

  it("stops on a parse failure, with the reason", async () => {
    const { client } = fakeClient(status("failed", "encrypted PDF"));
    await expect(waitUntilParsed(T, D, { client, sleep })).rejects.toThrow("Couldn't read the PDF: encrypted PDF.");
  });

  it("gives up after the timeout", async () => {
    const { client } = fakeClient(status("processing"), status("processing"), status("processing"));
    await expect(
      waitUntilParsed(T, D, { client, sleep, intervalMs: 1000, timeoutMs: 2000 }),
    ).rejects.toThrow(/taking a long time/);
  });
});

describe("attaching a PDF to a listed tender", () => {
  it("sends it as the main document, not the API's default (corrigendum)", async () => {
    const { client, requests } = fakeClient([
      202,
      { tender_id: T, document_id: D, parse_status: "pending", duplicate: false },
    ]);
    await attachTenderPdf(T, new File(["%PDF-1.7"], "tender.pdf", { type: "application/pdf" }), client);
    expect(new URL(requests[0].url).pathname).toBe(`/tenders/${T}/documents`);
    expect((await requests[0].formData()).get("kind")).toBe("main");
  });

  it("waits for the PDF to be read, then starts the analysis", async () => {
    const steps: string[] = [];
    const { client, requests } = fakeClient(
      [200, { tender_id: T, document_id: D, parse_status: "parsed", filename: "t.pdf" }],
      [202, { analysis_id: A, status: "pending", events_url: "/x" }],
    );
    const id = await analyseUploaded(
      { tender_id: T, document_id: D, parse_status: "pending" },
      C,
      { onReading: () => steps.push("reading"), onStarting: () => steps.push("starting") },
      client,
    );
    expect(id).toBe(A);
    expect(steps).toEqual(["reading", "starting"]);
    expect(requests.map((r) => r.method)).toEqual(["GET", "POST"]);
  });
});


// --- Phase 12c: "not a tender", the daily limit, the uploader's controls ----------

/** For 204 answers, which can't carry a body. */
function noContentClient(status = 204) {
  const requests: Request[] = [];
  const fetch = vi.fn(async (req: Request) => {
    requests.push(req);
    return status === 204
      ? new Response(null, { status })
      : new Response(JSON.stringify({ detail: "nope" }), { status, headers: { "Content-Type": "application/json" } });
  });
  return { client: createClient<paths>({ baseUrl: "http://api.test", fetch }), requests };
}

describe("not a tender", () => {
  const reason = "This doesn't look like a tender document. ... choose \"Analyse anyway\".";

  it("stops polling with a NotATenderError that carries the ids and the reason", async () => {
    const { client } = fakeClient(
      [200, { tender_id: T, document_id: D, parse_status: "pending", parse_error: null, filename: "t.pdf" }],
      [200, { tender_id: T, document_id: D, parse_status: "rejected", parse_error: reason, filename: "t.pdf" }],
    );
    const err = await waitUntilParsed(T, D, { client, sleep: async () => {} }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(NotATenderError);
    expect(err).toBeInstanceOf(ActionError);
    expect((err as NotATenderError).tenderId).toBe(T);
    expect((err as NotATenderError).documentId).toBe(D);
    expect((err as NotATenderError).message).toBe(reason);
  });

  it("analyse anyway posts to the override route", async () => {
    const { client, requests } = fakeClient([
      202,
      { tender_id: T, document_id: D, parse_status: "pending", duplicate: false },
    ]);
    await expect(analyseAnyway(T, D, client)).resolves.toMatchObject({ parse_status: "pending" });
    expect(requests[0].method).toBe("POST");
    expect(new URL(requests[0].url).pathname).toBe(`/tenders/${T}/documents/${D}/analyse-anyway`);
  });
});

describe("the daily upload limit", () => {
  it("shows the API's sentence", async () => {
    const detail = "Your company has uploaded 20 PDFs in the last 24 hours, the daily limit. Try again tomorrow.";
    const { client } = fakeClient([429, { detail }]);
    const file = new File(["%PDF-1.7"], "t.pdf", { type: "application/pdf" });
    await expect(uploadTender(file, client)).rejects.toThrow(detail);
  });
});

describe("deleting uploads", () => {
  it("deletes a tender", async () => {
    const { client, requests } = noContentClient();
    await expect(deleteTender(T, client)).resolves.toBeUndefined();
    expect(requests[0].method).toBe("DELETE");
    expect(new URL(requests[0].url).pathname).toBe(`/tenders/${T}`);
  });

  it("deletes one attached document", async () => {
    const { client, requests } = noContentClient();
    await deleteDocument(T, D, client);
    expect(new URL(requests[0].url).pathname).toBe(`/tenders/${T}/documents/${D}`);
  });

  it("explains why a readable document can't be removed", async () => {
    const { client } = noContentClient(409);
    await expect(deleteDocument(T, D, client)).rejects.toThrow("Only a rejected or unreadable PDF can be removed.");
  });
});
