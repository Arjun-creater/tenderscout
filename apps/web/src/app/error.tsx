"use client";

// Shown when a page fails to render, most often because the API couldn't be
// reached. Written for the user, not the developer: the details are in the
// API and Next.js server logs. (No company yet is not an error: pages render
// <NoCompany /> for it.) Error boundaries must be Client Components.
import { buttonClass } from "@/components/ui";

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <main className="mx-auto max-w-xl px-8 py-24">
      <h1 className="text-4xl font-bold">This page couldn&apos;t load</h1>
      <p className="mt-4 text-muted">
        TenderScout may be briefly unavailable. Please try again in a minute. If it keeps
        happening, write to{" "}
        <a href="mailto:support@tenderscout.in" className="underline">
          support@tenderscout.in
        </a>
        .
      </p>
      <button type="button" onClick={reset} className={buttonClass("primary", "mt-8")}>
        Try again
      </button>
    </main>
  );
}
