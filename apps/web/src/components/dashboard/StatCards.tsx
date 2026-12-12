import { StatCard } from "@/components/ui";
import type { Dashboard } from "@/lib/api/types";

/** The four summary cards. The API writes the detail lines (apps/api/routes/companies.py). */
export function StatCards({ d }: { d: Dashboard }) {
  return (
    <>
      <StatCard label="New matches today" value={d.new_matches.value} detail={d.new_matches.detail} />
      <StatCard label="Closing in 7 days" value={d.closing_soon.value} detail={d.closing_soon.detail} />
      <StatCard
        label="Bids in progress"
        value={d.bids_in_progress.value}
        detail={d.bids_in_progress.detail}
      />
      <StatCard
        label="Documents expiring"
        value={d.documents_expiring.value}
        detail={d.documents_expiring.detail}
        tone={d.documents_expiring.value > 0 ? "warn" : "default"}
      />
    </>
  );
}

export function StatCardsSkeleton() {
  return (
    <>
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="h-[10.5rem] animate-pulse rounded-2xl bg-sunken" aria-hidden />
      ))}
    </>
  );
}
