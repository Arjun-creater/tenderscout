import { Suspense } from "react";
import { BidsTable } from "@/components/bids/BidsTable";
import { NoCompany } from "@/components/NoCompany";
import { Card } from "@/components/ui";
import { api, currentCompanyId, unwrap } from "@/lib/api/server";
import { latestPerTender } from "@/lib/tenders";

export const metadata = { title: "My bids" };

/** Every tender you've analysed, newest first, with the agent's call and yours. */
export default function BidsPage() {
  return (
    <div className="space-y-8">
      <h1 className="text-5xl font-bold">My bids</h1>
      <Suspense fallback={<div className="h-96 animate-pulse rounded-2xl bg-sunken" aria-hidden />}>
        <Bids />
      </Suspense>
    </div>
  );
}

async function Bids() {
  const companyId = await currentCompanyId();
  if (companyId === null) return <NoCompany />;
  const analyses = unwrap(
    await api.GET("/companies/{company_id}/analyses", {
      params: { path: { company_id: companyId }, query: { limit: 200 } },
    }),
  );
  return (
    <Card>
      <BidsTable analyses={latestPerTender(analyses)} now={new Date()} />
    </Card>
  );
}
