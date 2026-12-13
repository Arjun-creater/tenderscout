import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { About, SECTIONS, SUPPORT_EMAIL } from "./About";

describe("About page", () => {
  it("links each top-bar item to a section on the page", () => {
    const { container } = render(<About />);
    const nav = screen.getByRole("navigation", { name: "About sections" });
    for (const s of SECTIONS) {
      expect(within(nav).getByRole("link", { name: s.label }).getAttribute("href")).toBe(`#${s.id}`);
      expect(container.querySelector(`#${s.id}`)).not.toBeNull();
    }
  });

  it("uses the same status labels as the analysis screen", () => {
    render(<About />);
    for (const label of ["Met", "Not met", "Missing document", "Check manually", "High", "Medium", "Low"]) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
  });

  it("gives the support email and leaves no placeholders", () => {
    const { container } = render(<About />);
    expect(screen.getByRole("link", { name: SUPPORT_EMAIL }).getAttribute("href")).toBe(`mailto:${SUPPORT_EMAIL}`);
    expect(container.textContent).not.toMatch(/\[YOUR|pricing/i);
  });

  it("says which portals are covered as they really are", () => {
    render(<About />);
    expect(screen.getByText(/Today: GeM/)).toBeTruthy();
    expect(screen.queryByText(/MahaTenders/)).toBeNull();
  });
});
