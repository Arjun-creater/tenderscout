"use server";
/**
 * Log in, sign up, log out and reset a password: Server Actions, so the
 * token goes from the API straight into an httpOnly cookie and never passes
 * through page JavaScript.
 *
 * Each form action takes (previous state, form data), the shape React's
 * useActionState expects, and returns what the form should show: an error,
 * or the values to keep in the fields (never the password).
 */
import { redirect } from "next/navigation";
import { api } from "./api/server";
import { safeNext } from "./auth-paths";
import { authErrorMessage, PASSWORD_RULE, passwordProblem } from "./auth-rules";
import { clearSession, saveSession } from "./session";

export interface FormState {
  error?: string;
  sent?: boolean;
  values?: Record<string, string>;
}

const text = (form: FormData, key: string) => String(form.get(key) ?? "").trim();

const UNREACHABLE = "TenderScout can't be reached right now. Try again in a minute.";

export async function logIn(_: FormState, form: FormData): Promise<FormState> {
  const email = text(form, "email");
  const remember = form.get("remember") === "on";
  let result;
  try {
    result = await api.POST("/auth/login", {
      body: { email, password: String(form.get("password") ?? ""), remember },
    });
  } catch {
    return { error: UNREACHABLE, values: { email } };
  }
  if (!result.data) {
    return { error: authErrorMessage(result.response.status, result.error), values: { email } };
  }
  await saveSession(result.data.token, result.data.expires_at, result.data.remember);
  redirect(safeNext(text(form, "next")));
}

/**
 * "Try the demo": a session for the shared demo account, no password. The API
 * decides whether there is a demo (DEMO_EMAIL) and what it may do.
 */
export async function tryDemo(_: FormState): Promise<FormState> {
  let result;
  try {
    result = await api.POST("/auth/demo");
  } catch {
    return { error: UNREACHABLE };
  }
  if (!result.data) return { error: authErrorMessage(result.response.status, result.error) };
  await saveSession(result.data.token, result.data.expires_at, false);
  redirect("/");
}

export async function signUp(_: FormState, form: FormData): Promise<FormState> {
  const values = {
    full_name: text(form, "full_name"),
    mobile: text(form, "mobile").replace(/\D/g, "").replace(/^91(?=\d{10}$)/, ""),
    email: text(form, "email"),
    company_name: text(form, "company_name"),
  };
  const password = String(form.get("password") ?? "");
  if (passwordProblem(password)) return { error: PASSWORD_RULE, values };
  let result;
  try {
    result = await api.POST("/auth/signup", {
      body: {
        ...values,
        mobile: values.mobile || null,
        password,
        // Not asked at sign-up any more: a digest is offered only where the
        // site can send one (Profile). The API still takes the field.
        wants_telegram_digest: false,
      },
    });
  } catch {
    return { error: UNREACHABLE, values };
  }
  if (!result.data) return { error: authErrorMessage(result.response.status, result.error), values };
  await saveSession(result.data.token, result.data.expires_at, false);
  // Step 2 of signing up: the company profile the matching depends on.
  redirect("/profile");
}

export async function logOut(): Promise<void> {
  try {
    await api.POST("/auth/logout"); // ends the session on the server too
  } catch {
    // The API being down mustn't keep someone logged in on this browser.
  }
  await clearSession();
  redirect("/login");
}

export async function requestReset(_: FormState, form: FormData): Promise<FormState> {
  const email = text(form, "email");
  try {
    const { response, error } = await api.POST("/auth/password-reset", { body: { email } });
    if (response.status !== 202) return { error: authErrorMessage(response.status, error), values: { email } };
  } catch {
    return { error: UNREACHABLE, values: { email } };
  }
  // The same answer whether or not the account exists.
  return { sent: true, values: { email } };
}

export async function resetPassword(_: FormState, form: FormData): Promise<FormState> {
  const password = String(form.get("password") ?? "");
  if (passwordProblem(password)) return { error: PASSWORD_RULE };
  if (password !== String(form.get("confirm") ?? "")) return { error: "The two passwords don't match." };
  let response, error;
  try {
    ({ response, error } = await api.POST("/auth/password-reset/confirm", {
      body: { token: text(form, "token"), password },
    }));
  } catch {
    return { error: UNREACHABLE };
  }
  if (response.status !== 204) return { error: authErrorMessage(response.status, error) };
  redirect("/login?reset=1");
}
