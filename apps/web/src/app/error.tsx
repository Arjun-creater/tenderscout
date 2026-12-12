"use client";

// Shown when a page can't load its data (the API is down, or no company is
// seeded yet). Error boundaries must be Client Components.
import { buttonClass } from "@/components/ui";

export default function ErrorPage({ error, reset }: { error: Error; reset: () => void }) {
  const noCompany = error.name === "NoCompanyError" || error.message.includes("make seed");
  return (
    <main className="mx-auto max-w-xl px-8 py-24">
      <h1 className="text-4xl font-bold">
        {noCompany ? "No company profile yet" : "Couldn't reach the TenderScout API"}
      </h1>
      <p className="mt-4 text-muted">
        {noCompany ? (
          <>Run <code>make seed</code> to create the demo company, then reload.</>
        ) : (
          <>Check that the stack is running (<code>make up</code>) and try again.</>
        )}
      </p>
      <button type="button" onClick={reset} className={buttonClass("primary", "mt-8")}>
        Try again
      </button>
    </main>
  );
}
