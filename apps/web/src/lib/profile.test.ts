import { describe, expect, it } from "vitest";
import { fromLakh, parseList, preferencesPatch, toLakh } from "./profile";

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
