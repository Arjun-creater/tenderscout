import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ForgotPasswordForm, LoginForm, ResetPasswordForm, SignupForm, TryDemo } from "./forms";

// The forms post to Server Actions; here they are stand-ins.
vi.mock("@/lib/auth-actions", () => ({
  logIn: vi.fn(async () => ({})),
  signUp: vi.fn(async () => ({})),
  requestReset: vi.fn(async () => ({})),
  resetPassword: vi.fn(async () => ({})),
  tryDemo: vi.fn(async () => ({})),
}));

let search = new URLSearchParams();
vi.mock("next/navigation", () => ({ useSearchParams: () => search }));

beforeEach(() => {
  search = new URLSearchParams();
});

describe("LoginForm", () => {
  it("has no OTP option and offers a password reset", () => {
    render(<LoginForm />);
    expect(screen.queryByText(/OTP/i)).toBeNull();
    expect(screen.getByRole("link", { name: "Forgot password?" }).getAttribute("href")).toBe("/forgot-password");
    expect(screen.getByRole("link", { name: "Create an account" }).getAttribute("href")).toBe("/signup");
  });

  it("carries ?next= so the person lands where they were going", () => {
    search = new URLSearchParams("next=/tenders");
    const { container } = render(<LoginForm />);
    expect((container.querySelector('input[name="next"]') as HTMLInputElement).value).toBe("/tenders");
  });

  it("confirms a password change", () => {
    search = new URLSearchParams("reset=1");
    render(<LoginForm />);
    expect(screen.getByRole("status").textContent).toMatch(/password is changed/);
  });
});

describe("TryDemo", () => {
  it("is one button, with no email or password to type", () => {
    const { container } = render(<TryDemo />);
    expect(screen.getByRole("button", { name: "Try the demo" })).toBeTruthy();
    expect(screen.getByText(/No sign-up needed/)).toBeTruthy();
    expect(container.querySelectorAll("input")).toHaveLength(0);
  });
});

describe("SignupForm", () => {
  it("asks for the profile basics, with no terms checkbox", () => {
    render(<SignupForm />);
    for (const label of ["Full name", "Mobile number", "Work email", "Company name", "Password"]) {
      expect(screen.getByLabelText(label)).toBeTruthy();
    }
    expect(screen.queryByText(/Terms of use|Privacy policy/)).toBeNull();
    expect(screen.queryByText(/Telegram/)).toBeNull(); // no digest promise at sign-up
  });

  it("flags a weak password as it's typed", () => {
    render(<SignupForm />);
    const password = screen.getByLabelText("Password");
    fireEvent.change(password, { target: { value: "short" } });
    expect(password.getAttribute("aria-invalid")).toBe("true");
    fireEvent.change(password, { target: { value: "tender-2026" } });
    expect(password.getAttribute("aria-invalid")).toBeNull();
  });
});

describe("password reset", () => {
  it("asks for the email", () => {
    render(<ForgotPasswordForm />);
    expect(screen.getByRole("button", { name: "Email me a reset link" })).toBeTruthy();
  });

  it("explains a link without a token instead of showing a form", () => {
    render(<ResetPasswordForm />);
    expect(screen.getByRole("alert").textContent).toMatch(/incomplete/);
    expect(screen.queryByLabelText("New password")).toBeNull();
  });

  it("shows the form with the token from the link", () => {
    search = new URLSearchParams("token=abc123");
    const { container } = render(<ResetPasswordForm />);
    expect((container.querySelector('input[name="token"]') as HTMLInputElement).value).toBe("abc123");
  });
});
