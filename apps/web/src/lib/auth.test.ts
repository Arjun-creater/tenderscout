import { describe, expect, it } from "vitest";
import { isPublicPath, safeNext } from "./auth-paths";
import { authErrorMessage, PASSWORD_RULE, passwordProblem } from "./auth-rules";

describe("safeNext", () => {
  it("returns to a page on this site", () => {
    expect(safeNext("/tenders?q=ups")).toBe("/tenders?q=ups");
    expect(safeNext("/analyses/abc")).toBe("/analyses/abc");
  });

  it.each(["https://evil.example", "//evil.example", "/\\evil.example", "evil", "", null, undefined])(
    "never leaves the site: %s",
    (next) => {
      expect(safeNext(next)).toBe("/");
    },
  );

  it("doesn't loop back to the login pages", () => {
    expect(safeNext("/login")).toBe("/");
    expect(safeNext("/signup?x=1")).toBe("/");
  });
});

describe("isPublicPath", () => {
  it("lets the logged-out pages through and nothing else", () => {
    for (const p of ["/login", "/signup", "/forgot-password", "/reset-password"]) expect(isPublicPath(p)).toBe(true);
    for (const p of ["/", "/tenders", "/profile", "/loginx", "/about"]) expect(isPublicPath(p)).toBe(false);
  });
});

describe("passwordProblem", () => {
  it("needs 8 characters and a number", () => {
    expect(passwordProblem("tender-2026")).toBeNull();
    expect(passwordProblem("short1")).toBe(PASSWORD_RULE);
    expect(passwordProblem("no-digits-here")).toBe(PASSWORD_RULE);
  });
});

describe("authErrorMessage", () => {
  it("passes the API's own sentence through", () => {
    expect(authErrorMessage(401, { detail: "Wrong email or password." })).toBe("Wrong email or password.");
  });

  it("names the field for validation errors", () => {
    const err = { detail: [{ loc: ["body", "mobile"], msg: "String should match pattern" }] };
    expect(authErrorMessage(422, err)).toBe("Enter a 10-digit Indian mobile number.");
    expect(authErrorMessage(422, { detail: [{ loc: ["body", "company_name"] }] })).toBe("Check the company name.");
  });

  it("has a fallback", () => {
    expect(authErrorMessage(500, undefined)).toBe("Something went wrong. Try again.");
  });
});
