"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useActionState, useState } from "react";
import { buttonClass, inputClass } from "@/components/ui";
import { type FormState, logIn, requestReset, resetPassword, signUp } from "@/lib/auth-actions";
import { PASSWORD_RULE, passwordProblem } from "@/lib/auth-rules";
import { FormError } from "./AuthShell";

const submitClass = buttonClass("primary", "w-full py-3.5 text-lg");
const linkClass = "font-semibold text-accent underline underline-offset-4 hover:text-accent-hover";

function Label({ htmlFor, children }: { htmlFor: string; children: React.ReactNode }) {
  return (
    <label htmlFor={htmlFor} className="mb-2 block font-medium">
      {children}
    </label>
  );
}

const field = `${inputClass} py-3.5 text-lg`;

/**
 * The shared demo login for recruiters and interviewers. Only the email is on
 * the page: the password is handed out by the owner, so the demo can't be
 * scripted against or abused by anyone who merely finds the site.
 */
export const DEMO_EMAIL = "demo@tenderscout.in";

function DemoAccount({ onUse }: { onUse: () => void }) {
  return (
    <section aria-label="Demo account" className="rounded-xl border border-line bg-sunken px-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-semibold">Just looking around?</p>
          <p className="text-muted">
            Log in as <span className="font-medium text-ink">{DEMO_EMAIL}</span>
          </p>
        </div>
        <button type="button" onClick={onUse} className={buttonClass("secondary", "px-4 py-2")}>
          Use demo account
        </button>
      </div>
      <p className="mt-2 text-sm text-subtle">The demo password is available from the owner on request.</p>
    </section>
  );
}

export function LoginForm() {
  const params = useSearchParams();
  const [state, action, pending] = useActionState<FormState, FormData>(logIn, {});
  const [email, setEmail] = useState(state.values?.email ?? "");
  const useDemo = () => {
    setEmail(DEMO_EMAIL);
    document.getElementById("password")?.focus();
  };
  return (
    <form action={action} className="space-y-6">
      <DemoAccount onUse={useDemo} />
      {params.get("reset") === "1" && !state.error && (
        <p role="status" className="rounded-xl bg-good-soft px-4 py-3 text-good">
          Your password is changed. Log in with the new one.
        </p>
      )}
      <input type="hidden" name="next" value={params.get("next") ?? ""} />
      <div>
        <Label htmlFor="email">Work email</Label>
        <input
          id="email"
          name="email"
          type="email"
          autoComplete="email"
          required
          placeholder="you@company.in"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className={field}
        />
      </div>
      <div>
        <div className="mb-2 flex items-baseline justify-between">
          <label htmlFor="password" className="font-medium">
            Password
          </label>
          <Link href="/forgot-password" className="text-accent underline underline-offset-4">
            Forgot password?
          </Link>
        </div>
        <input id="password" name="password" type="password" autoComplete="current-password" required className={field} />
      </div>
      <label className="flex items-center gap-3 text-muted">
        <input type="checkbox" name="remember" className="size-5 rounded border-line accent-accent" />
        Keep me logged in on this device
      </label>
      <FormError message={state.error} />
      <button type="submit" disabled={pending} className={submitClass}>
        {pending ? "Logging in…" : "Log in"}
      </button>
      <p className="text-center text-lg text-muted">
        New to TenderScout?{" "}
        <Link href="/signup" className={linkClass}>
          Create an account
        </Link>
      </p>
    </form>
  );
}

export function SignupForm() {
  const [state, action, pending] = useActionState<FormState, FormData>(signUp, {});
  const [password, setPassword] = useState("");
  const weak = password.length > 0 && passwordProblem(password);
  const v = state.values ?? {};
  return (
    <form action={action} className="space-y-6">
      <div className="grid gap-6 sm:grid-cols-2">
        <div>
          <Label htmlFor="full_name">Full name</Label>
          <input id="full_name" name="full_name" autoComplete="name" required defaultValue={v.full_name} className={field} />
        </div>
        <div>
          <Label htmlFor="mobile">Mobile number</Label>
          <div className="flex overflow-hidden rounded-xl border border-line bg-surface focus-within:ring-2 focus-within:ring-accent/30">
            <span className="grid place-items-center border-r border-line bg-sunken px-4 text-lg text-muted">+91</span>
            <input
              id="mobile"
              name="mobile"
              type="tel"
              inputMode="numeric"
              autoComplete="tel-national"
              pattern="[6-9][0-9]{9}"
              maxLength={10}
              title="10 digits, starting with 6, 7, 8 or 9"
              defaultValue={v.mobile}
              className="w-full bg-transparent px-4 py-3.5 text-lg outline-none"
            />
          </div>
        </div>
      </div>
      <div>
        <Label htmlFor="email">Work email</Label>
        <input
          id="email"
          name="email"
          type="email"
          autoComplete="email"
          required
          placeholder="you@company.in"
          defaultValue={v.email}
          className={field}
        />
      </div>
      <div>
        <Label htmlFor="company_name">Company name</Label>
        <input
          id="company_name"
          name="company_name"
          autoComplete="organization"
          required
          placeholder="As registered with GST"
          defaultValue={v.company_name}
          className={field}
        />
      </div>
      <div>
        <Label htmlFor="password">Password</Label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="new-password"
          required
          minLength={8}
          aria-describedby="password-rule"
          aria-invalid={weak ? true : undefined}
          onChange={(e) => setPassword(e.target.value)}
          className={field}
        />
        <p id="password-rule" className={`mt-2 ${weak ? "text-bad" : "text-subtle"}`}>
          {PASSWORD_RULE}
        </p>
      </div>
      <label className="flex items-center gap-3 text-muted">
        <input type="checkbox" name="telegram" className="size-5 rounded border-line accent-accent" />
        Send my daily tender digest on Telegram too (optional)
      </label>
      <FormError message={state.error} />
      <button type="submit" disabled={pending} className={submitClass}>
        {pending ? "Creating your account…" : "Create account"}
      </button>
      <p className="text-center text-lg text-muted">
        Already have an account?{" "}
        <Link href="/login" className={linkClass}>
          Log in
        </Link>
      </p>
    </form>
  );
}

export function ForgotPasswordForm() {
  const [state, action, pending] = useActionState<FormState, FormData>(requestReset, {});
  if (state.sent) {
    return (
      <div className="space-y-6">
        <p role="status" className="rounded-xl bg-good-soft px-4 py-3 text-good">
          If {state.values?.email} has an account, a reset link is on its way. It works once, for 30
          minutes. Check your spam folder if it doesn&rsquo;t arrive.
        </p>
        <Link href="/login" className={linkClass}>
          Back to log in
        </Link>
      </div>
    );
  }
  return (
    <form action={action} className="space-y-6">
      <div>
        <Label htmlFor="email">Work email</Label>
        <input
          id="email"
          name="email"
          type="email"
          autoComplete="email"
          required
          placeholder="you@company.in"
          defaultValue={state.values?.email}
          className={field}
        />
      </div>
      <FormError message={state.error} />
      <button type="submit" disabled={pending} className={submitClass}>
        {pending ? "Sending…" : "Email me a reset link"}
      </button>
      <p className="text-center text-lg text-muted">
        Remembered it?{" "}
        <Link href="/login" className={linkClass}>
          Log in
        </Link>
      </p>
    </form>
  );
}

export function ResetPasswordForm() {
  const token = useSearchParams().get("token") ?? "";
  const [state, action, pending] = useActionState<FormState, FormData>(resetPassword, {});
  if (!token) {
    return (
      <div className="space-y-6">
        <FormError message="This reset link is incomplete. Open the link from the email again, or ask for a new one." />
        <Link href="/forgot-password" className={linkClass}>
          Ask for a new link
        </Link>
      </div>
    );
  }
  return (
    <form action={action} className="space-y-6">
      <input type="hidden" name="token" value={token} />
      <div>
        <Label htmlFor="password">New password</Label>
        <input id="password" name="password" type="password" autoComplete="new-password" required minLength={8} className={field} />
        <p className="mt-2 text-subtle">{PASSWORD_RULE}</p>
      </div>
      <div>
        <Label htmlFor="confirm">New password again</Label>
        <input id="confirm" name="confirm" type="password" autoComplete="new-password" required className={field} />
      </div>
      <FormError message={state.error} />
      <button type="submit" disabled={pending} className={submitClass}>
        {pending ? "Saving…" : "Set new password"}
      </button>
    </form>
  );
}
