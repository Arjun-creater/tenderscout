"use client";

// Shown when a page fails to render, most often because the API couldn't be
// reached. Written for the user, not the developer: the details are in the
// API and Next.js server logs. (No company yet is not an error: pages render
// <NoCompany /> for it.) Error boundaries must be Client Components.
//
// "Try again" reloads the whole page rather than calling reset(): reset()
// only re-renders with the code already in the browser. After a deploy, a tab
// opened before it still holds the old build, whose Server Action ids the new
// server no longer knows ("Failed to find Server Action"), so only a reload,
// which fetches the new build, gets it working again.
import { buttonClass } from "@/components/ui";

function reloadPage(): void {
  window.location.reload();
}

export default function ErrorPage() {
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
      <button type="button" onClick={reloadPage} className={buttonClass("primary", "mt-8")}>
        Try again
      </button>
    </main>
  );
}
