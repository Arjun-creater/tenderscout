import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AnalyseButton } from "./AnalyseButton";
import { CONFIRM_DELETE, DeleteTenderButton } from "./DeleteTenderButton";
import { rejectedOf } from "@/lib/tenders";
import { NotATender } from "./NotATender";
import { UploadTender } from "./UploadTender";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const actions = vi.hoisted(() => {
  class ActionError extends Error {}
  class NotATenderError extends ActionError {
    constructor(
      readonly tenderId: string,
      readonly documentId: string,
      reason: string,
    ) {
      super(reason);
    }
  }
  return {
    ActionError,
    NotATenderError,
    uploadTender: vi.fn(),
    analyseUploaded: vi.fn(),
    analyseAnyway: vi.fn(),
    deleteTender: vi.fn(),
    deleteDocument: vi.fn(),
    startAnalysis: vi.fn(),
  };
});
vi.mock("@/lib/api/actions", () => actions);

const REASON = "This doesn't look like a tender document. We found none of them.";
const rejected = { tenderId: "t1", documentId: "d1", reason: REASON };

beforeEach(() => {
  vi.clearAllMocks();
});

describe("NotATender", () => {
  it("says why, and offers both choices", () => {
    render(<NotATender rejected={rejected} companyId="c1" ownTender />);
    expect(screen.getByText("Not a tender document")).toBeTruthy();
    expect(screen.getByText(REASON)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Analyse anyway" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Delete upload/ })).toBeTruthy();
  });

  it("analyse anyway re-reads the PDF, then opens the analysis", async () => {
    const up = { tender_id: "t1", document_id: "d1", parse_status: "pending", duplicate: false };
    actions.analyseAnyway.mockResolvedValue(up);
    actions.analyseUploaded.mockResolvedValue("a9");
    render(<NotATender rejected={rejected} companyId="c1" ownTender />);

    fireEvent.click(screen.getByRole("button", { name: "Analyse anyway" }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/analyses/a9"));
    expect(actions.analyseAnyway).toHaveBeenCalledWith("t1", "d1");
    expect(actions.analyseUploaded.mock.calls[0][0]).toBe(up);
  });

  it("deletes the whole tender when it was the person's own upload", async () => {
    actions.deleteTender.mockResolvedValue(undefined);
    render(<NotATender rejected={rejected} companyId="c1" ownTender />);
    fireEvent.click(screen.getByRole("button", { name: /Delete upload/ }));
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());
    expect(actions.deleteTender).toHaveBeenCalledWith("t1");
    expect(actions.deleteDocument).not.toHaveBeenCalled();
  });

  it("deletes only the rejected PDF when the tender has other documents", async () => {
    actions.deleteDocument.mockResolvedValue(undefined);
    render(<NotATender rejected={rejected} companyId="c1" ownTender={false} />);
    fireEvent.click(screen.getByRole("button", { name: /Delete upload/ }));
    await waitFor(() => expect(actions.deleteDocument).toHaveBeenCalledWith("t1", "d1"));
    expect(actions.deleteTender).not.toHaveBeenCalled();
  });
});

describe("rejectedOf", () => {
  const doc = (over: object) => ({ id: "d1", parse_status: "rejected", parse_error: REASON, uploaded_by_you: true, ...over });

  it("finds the person's own rejected PDF", () => {
    expect(rejectedOf({ id: "t1", documents: [doc({})] })).toEqual(rejected);
  });

  it("ignores someone else's rejected PDF, and readable ones", () => {
    expect(rejectedOf({ id: "t1", documents: [doc({ uploaded_by_you: false })] })).toBeNull();
    expect(rejectedOf({ id: "t1", documents: [doc({ parse_status: "parsed" })] })).toBeNull();
    expect(rejectedOf({ id: "t1" })).toBeNull();
  });
});

describe("UploadTender", () => {
  it("shows the rejection instead of an error when the PDF isn't a tender", async () => {
    actions.uploadTender.mockResolvedValue({ tender_id: "t1", document_id: "d1", parse_status: "pending" });
    actions.analyseUploaded.mockRejectedValue(new actions.NotATenderError("t1", "d1", REASON));
    render(<UploadTender companyId="c1" />);

    const file = new File(["%PDF-1.7"], "resume.pdf", { type: "application/pdf" });
    await act(async () => {
      fireEvent.change(screen.getByLabelText("Tender PDF"), { target: { files: [file] } });
    });

    expect(await screen.findByText("Not a tender document")).toBeTruthy();
    expect(screen.getByText(REASON)).toBeTruthy();
    expect(router.push).not.toHaveBeenCalled();
  });
});

describe("AnalyseButton", () => {
  const base = { tenderId: "t1", companyId: "c1", source: "manual" } as const;

  it("shows the uploader the rejection and its choices", () => {
    render(<AnalyseButton {...base} pdfStatus="rejected" rejected={rejected} ownTender />);
    expect(screen.getByText(REASON)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Analyse anyway" })).toBeTruthy();
  });

  it("never offers to attach a PDF to a shared tender", () => {
    render(<AnalyseButton {...base} source="gem" pdfStatus="none" align="end" />);
    expect(screen.queryByRole("button", { name: /Attach/ })).toBeNull();
    expect(screen.getByText(/No document link on GeM/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Upload it" }).getAttribute("href")).toBe("/tenders");
  });

  it("tells the owner of an unreadable upload what to do", () => {
    render(<AnalyseButton {...base} pdfStatus="failed" ownTender />);
    expect(screen.getByText(/couldn't be read\. Delete this upload/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Upload it" })).toBeNull();
  });
});

describe("DeleteTenderButton", () => {
  it("asks first, and does nothing if the person says no", () => {
    const confirm = vi.fn(() => false);
    render(<DeleteTenderButton tenderId="t1" title="My tender" confirm={confirm} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete upload: My tender" }));
    expect(confirm).toHaveBeenCalledWith(CONFIRM_DELETE);
    expect(actions.deleteTender).not.toHaveBeenCalled();
  });

  it("deletes and refreshes the list once confirmed", async () => {
    actions.deleteTender.mockResolvedValue(undefined);
    render(<DeleteTenderButton tenderId="t1" title="My tender" confirm={() => true} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete upload: My tender" }));
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());
    expect(actions.deleteTender).toHaveBeenCalledWith("t1");
  });
});
