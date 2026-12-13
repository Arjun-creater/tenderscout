import { describe, expect, it } from "vitest";
import { lastCompleteFinancialYear, validFinancialYear } from "./india";
import { businessPatch, fromLakh, parseList, preferencesPatch, toLakh } from "./profile";

describe("lists", () => {
  it("trims, drops blanks and repeats (any case), keeps order", () => {
    expect(parseList(" CCTV, access  control,,cctv\nMaharashtra ")).toEqual(["CCTV", "access control", "Maharashtra"]);
    expect(parseList("  ")).toEqual([]);
  });
});

describe("amounts in lakh", () => {
  it("converts both ways", () => {
    expect(toLakh("2000000.00")).toBe("20");
    expect(toLakh("250000")).toBe("2.5");
    expect(toLakh(null)).toBe("");
    expect(fromLakh("20", "x")).toBe(2_000_000);
    expect(fromLakh("1,500", "x")).toBe(150_000_000); // commas typed in are ignored
    expect(fromLakh(" ", "x")).toBeNull();
  });

  it("rejects what isn't an amount", () => {
    expect(() => fromLakh("abc", "Largest tender")).toThrow("Largest tender: enter an amount");
    expect(() => fromLakh("-5", "x")).toThrow();
  });
});

describe("preferences patch", () => {
  const current = {
    sectors: ["CCTV"],
    keywords: ["camera"],
    operating_states: ["Maharashtra"],
    min_tender_value: "1000000.00",
    max_tender_value: null,
  };
  const form = { sectors: "CCTV", keywords: "camera", states: "Maharashtra", minLakh: "10", maxLakh: "" };

  it("sends only what changed", () => {
    expect(preferencesPatch(form, current)).toEqual({});
    expect(preferencesPatch({ ...form, keywords: "camera, NVR", maxLakh: "200" }, current)).toEqual({
      keywords: ["camera", "NVR"],
      max_tender_value: 20_000_000,
    });
    expect(preferencesPatch({ ...form, minLakh: "" }, current)).toEqual({ min_tender_value: null });
  });

  it("checks the form before the API does", () => {
    expect(() => preferencesPatch({ ...form, minLakh: "300", maxLakh: "200" }, current)).toThrow(/can't be more/);
    expect(() => preferencesPatch({ ...form, sectors: " , " }, current)).toThrow(/at least one sector/);
  });
});

describe("businessPatch", () => {
  const base = {
    gstin: "",
    pan: "",
    udyam_no: "",
    msme_category: "",
    state: "",
    founded_year: "",
    net_worth_lakh: "",
    turnover: [] as Array<{ financial_year: string; lakh: string }>,
    contact_name: "",
    notify_email: "",
  };

  it("sends nothing when nothing changed", () => {
    expect(businessPatch(base, { ...base }, 2026)).toEqual({});
  });

  it("allows a negative net worth (it happens) in lakh", () => {
    expect(businessPatch(base, { ...base, net_worth_lakh: "-3.5" }, 2026)).toEqual({ net_worth: -350_000 });
  });

  it.each([
    [{ gstin: "07ABCDE1234F1Z" }, /GSTIN/],
    [{ pan: "ABCD1234F" }, /PAN: 10 characters/],
    [{ udyam_no: "UDYAM-DL-7-12345" }, /Udyam/],
    [{ founded_year: "2031" }, /Founded/],
    [{ turnover: [{ financial_year: "2024-26", lakh: "5" }] }, /isn't a financial year/],
    [
      {
        turnover: [
          { financial_year: "2024-25", lakh: "5" },
          { financial_year: "2024-25", lakh: "6" },
        ],
      },
      /listed twice/,
    ],
    [{ turnover: [{ financial_year: "2024-25", lakh: "" }] }, /amount in lakh, or remove/],
  ])("explains %o", (change, message) => {
    expect(() => businessPatch(base, { ...base, ...change }, 2026)).toThrow(message);
  });

  it("ignores fully blank turnover rows", () => {
    expect(businessPatch(base, { ...base, turnover: [{ financial_year: "", lakh: "" }] }, 2026)).toEqual({});
  });
});

describe("financial years", () => {
  it("suggests the last complete April-March year", () => {
    expect(lastCompleteFinancialYear(new Date(2026, 11, 13))).toBe("2025-26");
    expect(lastCompleteFinancialYear(new Date(2026, 2, 31))).toBe("2024-25"); // still in FY 2025-26
    expect(lastCompleteFinancialYear(new Date(2026, 3, 1))).toBe("2025-26");
  });

  it("knows a financial year when it sees one", () => {
    expect(validFinancialYear("1999-00")).toBe(true);
    expect(validFinancialYear("2024-25")).toBe(true);
    expect(validFinancialYear("2024-26")).toBe(false);
    expect(validFinancialYear("FY24")).toBe(false);
  });
});
