import { describe, expect, it } from "vitest";
import {
  daysLeft,
  daysLeftLabel,
  deadline,
  financialYear,
  greeting,
  inrShort,
  mask,
  shortDate,
} from "./format";

describe("inrShort: lakh and crore as the mockups show them", () => {
  it.each([
    [6_400_000, "₹64 L"],
    [128_000, "₹1.28 L"],
    [2_000_000, "₹20 L"],
    [18_000_000, "₹1.8 Cr"],
    [30_000_000, "₹3 Cr"],
    [520_000_000, "₹52 Cr"],
    ["4800000.00", "₹48 L"],
    [45_000, "₹45,000"],
  ])("%s -> %s", (input, expected) => {
    expect(inrShort(input)).toBe(expected);
  });

  it("unknown amounts are null, not ₹0", () => {
    expect(inrShort(null)).toBeNull();
    expect(inrShort(undefined)).toBeNull();
    expect(inrShort("")).toBeNull();
    expect(inrShort("abc")).toBeNull();
  });
});

describe("dates are always IST, whatever the machine's zone", () => {
  // 21 Dec 2026, 15:00 IST = 09:30 UTC. The test runner is in New York.
  const iso = "2026-12-21T09:30:00Z";

  it("formats in IST", () => {
    expect(shortDate(iso)).toBe("21 Dec");
    expect(deadline(iso)).toBe("21 Dec, 15:00");
  });

  it("counts calendar days in IST", () => {
    // 20 Dec, 23:00 IST: the deadline is tomorrow in India, though the same
    // UTC date would make it look further away.
    const now = new Date("2026-12-20T17:30:00Z");
    expect(daysLeft(iso, now)).toBe(1);
    // Just after midnight IST on 21 Dec: closes today.
    expect(daysLeft(iso, new Date("2026-12-20T18:40:00Z"))).toBe(0);
    expect(daysLeft(iso, new Date("2026-12-25T00:00:00Z"))).toBe(-4);
  });

  it("labels days left", () => {
    expect(daysLeftLabel(11)).toBe("11 days left");
    expect(daysLeftLabel(1)).toBe("1 day left");
    expect(daysLeftLabel(0)).toBe("closes today");
    expect(daysLeftLabel(-2)).toBe("closed");
  });

  it("greets by the hour in India", () => {
    expect(greeting(new Date("2026-12-10T02:00:00Z"))).toBe("Good morning"); // 07:30 IST
    expect(greeting(new Date("2026-12-10T08:30:00Z"))).toBe("Good afternoon"); // 14:00 IST
    expect(greeting(new Date("2026-12-10T14:00:00Z"))).toBe("Good evening"); // 19:30 IST
  });
});

describe("identity numbers and financial years", () => {
  it("masks the middle", () => {
    expect(mask("27AABCS1234F1Z5")).toBe("27AAB••••••1Z5");
    expect(mask(null)).toBe("—");
    expect(mask("SHORT")).toBe("SHORT");
  });

  it("formats financial years", () => {
    expect(financialYear("2022-23")).toBe("FY 2022–23");
  });
});
