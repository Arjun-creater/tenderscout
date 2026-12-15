import Link from "next/link";
import { currentUser } from "@/lib/api/server";

/**
 * Shown to visitors of the shared demo account (the login page's "Try the
 * demo"), so the read-only profile and small limits aren't a surprise.
 */
export async function DemoBanner() {
  const me = await currentUser();
  if (!me.is_demo) return null;
  return (
    <div role="note" className="mb-8 rounded-xl border border-line bg-sunken px-5 py-3 text-muted">
      <span className="font-semibold text-ink">You&rsquo;re in the demo.</span> Everyone who tries TenderScout
      shares this sample company, so its profile is read-only and there are a few analyses a day. What you
      upload or analyse is cleared after a day.{" "}
      <Link href="/signup" className="font-semibold text-accent underline underline-offset-4">
        Sign up free
      </Link>{" "}
      to use your own company.
    </div>
  );
}
