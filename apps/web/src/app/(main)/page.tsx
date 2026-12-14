import Link from "next/link";
import { Suspense } from "react";
import { ActivityFeed } from "@/components/dashboard/ActivityFeed";
import { MatchesTable } from "@/components/dashboard/MatchesTable";
import { StatCards, StatCardsSkeleton } from "@/components/dashboard/StatCards";
import { NoCompany } from "@/components/NoCompany";
import { SearchBox } from "@/components/tenders/SearchBox";
import { UploadTender } from "@/components/tenders/UploadTender";
import { Card, CardHeader, FilterPill } from "@/components/ui";
import { api, currentCompanyId, getCompany, unwrap } from "@/lib/api/server";
import { dayHeading, greeting } from "@/lib/format";
import { filterMatches, isClosingSoon, type MatchFilter, parseMatchFilter, stillOpen } from "@/lib/tenders";

type SearchParams = PageProps<"/">["searchParams"];

/**
 * The dashboard. The page itself is static; each section reads the API and
 * streams in behind its own <Suspense> skeleton, so a slow section (activity
 * reads several tables) doesn't hold up the others.
 */
export default function DashboardPage({ searchParams }: PageProps<"/">) {
  return (
    <Suspense fallback={<HeaderSkeleton />}>
      <Dashboard searchParams={searchParams} />
    </Suspense>
  );
}

async function Dashboard({ searchParams }: { searchParams: SearchParams }) {
  const companyId = await currentCompanyId();
  if (companyId === null) return <NoCompany />;
  const company = await getCompany(companyId);
  // Read the clock after the fetches above: Next.js prerenders what comes
  // before any request-time data, and "now" must not be baked in at build time.
  const now = new Date();
  const firstName = company.contact_name?.split(" ")[0];

  return (
    <div className="space-y-8">
      <header className="flex flex-wrap items-end justify-between gap-6">
        <div>
          <p className="text-muted">{dayHeading(now.toISOString())}</p>
          <h1 className="mt-1 text-5xl font-bold">
            {greeting(now)}
            {firstName ? `, ${firstName}` : ""}
          </h1>
        </div>
        <div className="flex flex-wrap items-start gap-3">
          <SearchBox className="w-80" />
          <UploadTender companyId={companyId} />
        </div>
      </header>

      <section aria-label="Summary" className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-4">
        <Suspense fallback={<StatCardsSkeleton />}>
          <Stats companyId={companyId} />
        </Suspense>
      </section>

      <div className="grid gap-6 2xl:grid-cols-[minmax(0,1fr)_22rem]">
        <Suspense fallback={<CardSkeleton title="Matched tenders" />}>
          <Matches companyId={companyId} searchParams={searchParams} />
        </Suspense>
        <Suspense fallback={<CardSkeleton title="Agent activity" />}>
          <Activity companyId={companyId} />
        </Suspense>
      </div>
    </div>
  );
}

async function Stats({ companyId }: { companyId: string }) {
  const d = unwrap(
    await api.GET("/companies/{company_id}/dashboard", { params: { path: { company_id: companyId } } }),
  );
  return <StatCards d={d} />;
}

async function Matches({ companyId, searchParams }: { companyId: string; searchParams: SearchParams }) {
  const [matches, params] = await Promise.all([
    api
      .GET("/companies/{company_id}/matches", {
        params: { path: { company_id: companyId }, query: { limit: 50 } },
      })
      .then(unwrap),
    searchParams,
  ]);
  const now = new Date();
  const open = matches.filter((m) => stillOpen(m, now));
  const filter = parseMatchFilter(params.f);
  const shown = filterMatches(open, filter, now);
  const counts: Record<MatchFilter, number> = {
    all: open.length,
    eligible: filterMatches(open, "eligible", now).length,
    closing: open.filter((m) => isClosingSoon(m.bid_deadline, now)).length,
  };
  const pills: Array<[MatchFilter, string, string]> = [
    ["all", "All", "/"],
    ["eligible", "Eligible", "/?f=eligible"],
    ["closing", "Closing soon", "/?f=closing"],
  ];

  return (
    <Card className="min-w-0">
      <CardHeader
        title="Matched tenders"
        subtitle={
          <>
            Open tenders the matching agent scored against your company profile each morning,
            best fit first. 60% and above is a good fit (these go in your daily digest).
            Eligibility is checked only when you analyse a tender. To see every tender, use the{" "}
            <Link href="/tenders" className="underline">
              Tenders page
            </Link>
            .
          </>
        }
        divided
        action={
          <nav aria-label="Filter matches" className="flex flex-wrap gap-2">
            {pills.map(([key, label, href]) => (
              <FilterPill key={key} href={href} active={filter === key}>
                {label} {counts[key]}
              </FilterPill>
            ))}
          </nav>
        }
      />
      <MatchesTable
        matches={shown}
        companyId={companyId}
        now={now}
        empty={
          open.length === 0
            ? "No open matches yet. The matching agent runs every morning; run `make match` to run it now."
            : "No matched tenders fit this filter."
        }
      />
    </Card>
  );
}

async function Activity({ companyId }: { companyId: string }) {
  const items = unwrap(
    await api.GET("/companies/{company_id}/activity", {
      params: { path: { company_id: companyId }, query: { limit: 20 } },
    }),
  );
  return (
    <Card className="h-fit">
      <CardHeader title="Agent activity" />
      <ActivityFeed items={items} />
    </Card>
  );
}

function HeaderSkeleton() {
  return (
    <div className="space-y-8" aria-hidden>
      <div className="h-20 w-96 animate-pulse rounded-2xl bg-sunken" />
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-4">
        <StatCardsSkeleton />
      </div>
    </div>
  );
}

function CardSkeleton({ title }: { title: string }) {
  return (
    <Card className="h-fit min-w-0">
      <CardHeader title={title} />
      <div className="space-y-3 px-7 pb-7" aria-hidden>
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-12 animate-pulse rounded-xl bg-sunken" />
        ))}
      </div>
    </Card>
  );
}
