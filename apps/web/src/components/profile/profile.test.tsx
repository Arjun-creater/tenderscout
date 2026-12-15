import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CompanyView, DocumentsView, DocumentView } from "@/lib/api/types";
import { BusinessDetails } from "./BusinessDetails";
import { Documents } from "./Documents";
import { Preferences } from "./Preferences";
import { Projects } from "./Projects";

// The forms call the API through these; the tests check what they would send.
const api = vi.hoisted(() => ({
  updateCompany: vi.fn(),
  uploadCompanyDocument: vi.fn(),
  addProject: vi.fn(),
}));
vi.mock("@/lib/api/actions", async (orig) => ({ ...(await orig<object>()), ...api }));

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push: vi.fn() }) }));

beforeEach(() => {
  vi.clearAllMocks();
  api.updateCompany.mockResolvedValue({});
  api.uploadCompanyDocument.mockResolvedValue({});
  api.addProject.mockResolvedValue({});
});

function company(over: Partial<CompanyView> = {}): CompanyView {
  return {
    id: "c1",
    name: "Sharma Infotech Pvt Ltd",
    contact_name: "Arjun",
    founded_year: 2014,
    gstin: "27ABCDE1234F1Z5",
    pan: "ABCDE1234F",
    udyam_no: "UDYAM-MH-26-0012345",
    msme_category: "small",
    state: "Maharashtra",
    annual_turnover: [
      { financial_year: "2024-25", turnover: "6100000.00" },
      { financial_year: "2023-24", turnover: "5600000.00" },
    ],
    average_turnover_last_3_fy: "5300000.00",
    net_worth: "2300000.00",
    sectors: ["CCTV and surveillance"],
    operating_states: ["Maharashtra"],
    keywords: ["CCTV", "NVR"],
    min_tender_value: "1000000.00",
    max_tender_value: null,
    effective_max_tender_value: "26500000.00",
    notify_email: "owner@example.com",
    telegram_chat_id: null,
    digest: { channels: ["email"], available: ["email"], time: "13:15 IST" },
    matching: { max_value_multiple: 5, min_days_to_deadline: 3, min_score: 60 },
    completeness: { percent: 100, missing: [], missing_documents: 0 },
    ...over,
  } as CompanyView;
}

function doc(over: Partial<DocumentView> = {}): DocumentView {
  return {
    id: "d1",
    doc_type: "iso",
    title: "ISO 9001:2015 certificate",
    issued_by: "TÜV SUD",
    issued_on: "2023-11-12",
    valid_until: "2026-11-11",
    status: "expired",
    days_left: -31,
    updated_at: "2026-01-01T00:00:00Z",
    ...over,
  } as DocumentView;
}

// Field puts the hint inside the label, so match on how the label starts.
const field = (name: string | RegExp) => screen.getByLabelText(typeof name === "string" ? new RegExp(`^${name}`) : name);
const type = (name: string | RegExp, value: string) => fireEvent.change(field(name), { target: { value } });
const form = () => within(document.getElementById("document-form")!);

describe("BusinessDetails", () => {
  it("asks for a digest email only where the site can send email", () => {
    const noDigest = company({ digest: { channels: [], available: [], time: "13:15 IST" } });
    const { unmount } = render(<BusinessDetails c={company()} />);
    expect(screen.getByText(/Digest email/)).toBeTruthy();
    unmount();
    render(<BusinessDetails c={noDigest} />);
    expect(screen.queryByText(/Digest email/)).toBeNull();
  });

  it("masks identity numbers and shows turnover in lakh", () => {
    render(<BusinessDetails c={company()} />);
    expect(screen.queryByText("27ABCDE1234F1Z5")).toBeNull();
    expect(screen.getByText("₹61 L")).toBeTruthy();
    expect(screen.getByText("₹53 L")).toBeTruthy();
  });

  it("rejects a founded year that isn't a year, without calling the API", async () => {
    render(<BusinessDetails c={company()} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit details" }));
    type("Founded", "20x1");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/year like 2011/);
    expect(api.updateCompany).not.toHaveBeenCalled();
  });

  it("fills in an empty profile: identity, category, state, net worth and turnover", async () => {
    const empty = company({
      gstin: null,
      pan: null,
      udyam_no: null,
      msme_category: null,
      state: null,
      net_worth: null,
      annual_turnover: [],
    });
    render(<BusinessDetails c={empty} />);
    expect(screen.getByText("Not added yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit details" }));
    type("GSTIN", "07abcde1234f1z5"); // lower case is fine: it's upper-cased
    type("PAN", "ABCDE1234F");
    type("Udyam number", "UDYAM-DL-07-0012345");
    type("MSME category", "micro");
    type("Registered in", "Delhi");
    type(/^Net worth/, "45");
    fireEvent.click(screen.getByRole("button", { name: "Add a year" }));
    fireEvent.change(screen.getByLabelText("Financial year, row 1"), { target: { value: "2024-25" } });
    fireEvent.change(screen.getByLabelText("Turnover in lakh, 2024-25"), { target: { value: "61" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(api.updateCompany).toHaveBeenCalledWith("c1", {
      gstin: "07ABCDE1234F1Z5",
      pan: "ABCDE1234F",
      udyam_no: "UDYAM-DL-07-0012345",
      msme_category: "micro",
      state: "Delhi",
      net_worth: 4_500_000,
      annual_turnover: [{ financial_year: "2024-25", turnover: 6_100_000 }],
    });
  });

  it("removes a turnover year and sends only that change", async () => {
    render(<BusinessDetails c={company()} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit details" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove 2023-24" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(api.updateCompany).toHaveBeenCalledWith("c1", {
      annual_turnover: [{ financial_year: "2024-25", turnover: 6_100_000 }],
    });
  });

  it("stops a PAN that doesn't match the GSTIN", async () => {
    render(<BusinessDetails c={company()} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit details" }));
    type("PAN", "ZZZZZ9999Z");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/match characters 3 to 12/);
    expect(api.updateCompany).not.toHaveBeenCalled();
  });
});

describe("Preferences", () => {
  it("shows the daily digest only where the site can send one", () => {
    const { unmount } = render(<Preferences c={company()} />);
    expect(screen.getByText("Daily digest")).toBeTruthy();
    expect(screen.getByText("13:15 IST, by email")).toBeTruthy();
    unmount();
    render(<Preferences c={company({ digest: { channels: [], available: [], time: "13:15 IST" } })} />);
    expect(screen.queryByText("Daily digest")).toBeNull();
  });

  it("sends only the fields that changed, then refreshes the page", async () => {
    render(<Preferences c={company()} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    type("Keywords", "CCTV, NVR, access control");
    type("Largest tender", "150");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(api.updateCompany).toHaveBeenCalledWith("c1", {
      keywords: ["CCTV", "NVR", "access control"],
      max_tender_value: 15_000_000,
    });
  });

  it("closes without a request when nothing changed", () => {
    render(<Preferences c={company()} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(api.updateCompany).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Edit" })).toBeTruthy();
  });

  it("shows the API's error and keeps the form open", async () => {
    api.updateCompany.mockRejectedValue(new Error("Couldn't save: try again."));
    render(<Preferences c={company()} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    type("Smallest tender", "20");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save: try again.");
    expect(refresh).not.toHaveBeenCalled();
  });
});

describe("Documents", () => {
  const docs: DocumentsView = {
    documents: [
      doc(),
      doc({ id: "d2", doc_type: "gst", title: "GST registration", issued_by: null, issued_on: null, valid_until: null, status: "no_expiry", days_left: null }),
    ],
    missing: [
      {
        flag_id: "f1",
        doc_type: "iso",
        reason: "The tender needs a valid ISO 9001 certificate (p. 2).",
        tender_id: "t1",
        analysis_id: "a1",
        flagged_at: "2026-12-10T00:00:00Z",
      },
    ],
  } as DocumentsView;

  beforeEach(() => {
    // jsdom has no layout, so scrolling the form into view is a no-op here.
    Element.prototype.scrollIntoView = vi.fn();
  });

  it("lists flagged documents first and shows each status", () => {
    render(<Documents companyId="c1" docs={docs} />);
    expect(screen.getByText("Needed by a tender you analysed")).toBeTruthy();
    expect(screen.getByRole("link", { name: "See the analysis" }).getAttribute("href")).toBe("/analyses/a1");
    expect(within(screen.getByRole("link", { name: "GST registration" }).closest("tr")!).getByText("No expiry")).toBeTruthy();
    expect(within(screen.getByText("ISO 9001:2015 certificate").closest("tr")!).getByText("Expired")).toBeTruthy();
  });

  it("uploading a flagged document replaces the expired one in place", async () => {
    render(<Documents companyId="c1" docs={docs} />);
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect((field("Type") as HTMLSelectElement).disabled).toBe(true);

    const file = new File(["%PDF-1.7"], "iso.pdf", { type: "application/pdf" });
    fireEvent.change(field("File"), { target: { files: [file] } });
    fireEvent.change(field("Valid until"), { target: { value: "2029-11-11" } });
    fireEvent.click(form().getByRole("button", { name: "Replace" }));

    await waitFor(() => expect(api.uploadCompanyDocument).toHaveBeenCalled());
    expect(api.uploadCompanyDocument).toHaveBeenCalledWith(
      "c1",
      expect.objectContaining({ file, doc_type: "iso", replaces: "d1", valid_until: "2029-11-11", title: "ISO 9001:2015 certificate" }),
    );
  });

  it("asks for a file and checks the dates before uploading", async () => {
    render(<Documents companyId="c1" docs={docs} />);
    fireEvent.click(screen.getByRole("button", { name: "Add document" }));
    fireEvent.click(form().getByRole("button", { name: "Upload" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Choose the file to upload.");

    fireEvent.change(field("File"), { target: { files: [new File(["x"], "a.pdf", { type: "application/pdf" })] } });
    fireEvent.change(field("Issued on"), { target: { value: "2026-05-01" } });
    fireEvent.change(field("Valid until"), { target: { value: "2026-04-01" } });
    fireEvent.click(form().getByRole("button", { name: "Upload" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/before the issue date/);
    expect(api.uploadCompanyDocument).not.toHaveBeenCalled();
  });
});

describe("Projects", () => {
  it("converts the value from lakh to rupees", async () => {
    render(<Projects companyId="c1" projects={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));
    type("Project", "CCTV at 12 bus depots");
    type(/^Client$/, "PMPML");
    type("Value", "18.5");
    type("Completed", "2026-03-31");
    // The header button hides while the form is open, so this is the submit.
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));

    await waitFor(() => expect(api.addProject).toHaveBeenCalled());
    expect(api.addProject).toHaveBeenCalledWith("c1", {
      title: "CCTV at 12 bus depots",
      client_name: "PMPML",
      client_type: "state_govt",
      value: 1_850_000,
      start_date: null,
      end_date: "2026-03-31",
    });
  });

  it("needs a title, client and value", async () => {
    render(<Projects companyId="c1" projects={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Title, client and value are needed.");
    expect(api.addProject).not.toHaveBeenCalled();
  });
});
