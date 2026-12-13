import type { ReactNode } from "react";
import { Logo } from "@/components/shell/Logo";

/**
 * The logged-out pages: a dark panel that says what TenderScout is, and the
 * form. The panel hides on small screens so the form comes first.
 */
export function AuthShell({
  headline,
  aside,
  footnote,
  children,
}: {
  headline: string;
  aside: ReactNode;
  footnote: string;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-screen bg-paper">
      <aside className="hidden w-1/3 min-w-[26rem] flex-col bg-ink px-20 py-16 text-white lg:flex">
        <Logo inverse />
        <div className="mt-auto">
          <h2 className="font-display text-5xl font-bold leading-tight">{headline}</h2>
          <div className="mt-10">{aside}</div>
        </div>
        <p className="mt-16 text-white/55">{footnote}</p>
      </aside>
      <main className="flex flex-1 items-center justify-center px-8 py-16">
        <div className="w-full max-w-xl">{children}</div>
      </main>
    </div>
  );
}

/** A title and a line under it, at the top of each form. */
export function FormHeading({ title, subtitle }: { title: string; subtitle: ReactNode }) {
  return (
    <header className="mb-8">
      <h1 className="font-display text-5xl font-bold">{title}</h1>
      <p className="mt-3 text-lg text-muted">{subtitle}</p>
    </header>
  );
}

/** The error under a form, announced to screen readers when it appears. */
export function FormError({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p role="alert" className="rounded-xl border border-bad/20 bg-bad-soft px-4 py-3 text-bad">
      {message}
    </p>
  );
}
