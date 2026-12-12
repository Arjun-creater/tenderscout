"use client";

// Shown when a page can't load its data, almost always because the API is
// down. (No company yet is not an error: pages render <NoCompany /> for it.)
// Error boundaries must be Client Components.
import { buttonClass } from "@/components/ui";

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <main className="mx-auto max-w-xl px-8 py-24">
      <h1 className="text-4xl font-bold">Couldn&apos;t reach the TenderScout API</h1>
      <p className="mt-4 text-muted">
        Check that the stack is running (<code>make up</code>) and try again.
      </p>
      <button type="button" onClick={reset} className={buttonClass("primary", "mt-8")}>
        Try again
      </button>
    </main>
  );
}
