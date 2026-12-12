import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Chip } from "@/components/ui";
import { checkLook, documentLook, eligibilityTone, recommendationLook } from "./status";

describe("status looks", () => {
  it("maps every check status, and never shows an unknown one as met", () => {
    expect(checkLook("met")).toEqual({ label: "Met", tone: "good" });
    expect(checkLook("not_met").tone).toBe("bad");
    expect(checkLook("missing_doc")).toEqual({ label: "Missing document", tone: "warn" });
    expect(checkLook("unclear").label).toBe("Check manually");
    expect(checkLook("something_new").tone).toBe("neutral");
    expect(checkLook(undefined).label).toBe("Not checked");
  });

  it("documents", () => {
    expect(documentLook("expiring", 35)).toEqual({ label: "Expires in 35 days", tone: "warn" });
    expect(documentLook("expiring", 1).label).toBe("Expires in 1 day");
    expect(documentLook("expiring", 0).label).toBe("Expires today");
    expect(documentLook("expired").tone).toBe("bad");
    expect(documentLook("no_expiry")).toEqual({ label: "Valid", tone: "good" });
  });

  it("eligibility and recommendations", () => {
    expect(eligibilityTone("eligible")).toBe("good");
    expect(eligibilityTone("missing_docs")).toBe("warn");
    expect(eligibilityTone("not_eligible")).toBe("bad");
    expect(recommendationLook("no_bid").label).toBe("No bid");
    expect(recommendationLook(null).label).toBe("Pending");
  });

  it("a chip renders its label with its tone's colours", () => {
    render(<Chip tone="warn">1 document missing</Chip>);
    const chip = screen.getByText("1 document missing");
    expect(chip.className).toContain("bg-warn-soft");
    expect(chip.className).toContain("text-warn");
  });
});
