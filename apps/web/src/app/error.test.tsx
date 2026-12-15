import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ErrorPage from "./error";

const original = window.location;
afterEach(() => {
  Object.defineProperty(window, "location", { configurable: true, value: original });
});

it("reloads the whole page on Try again, so a tab from before a deploy gets the new build", () => {
  const reload = vi.fn();
  Object.defineProperty(window, "location", { configurable: true, value: { ...original, reload } });
  render(<ErrorPage />);
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(reload).toHaveBeenCalledOnce();
});
