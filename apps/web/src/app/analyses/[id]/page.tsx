import { notFound } from "next/navigation";
import { Suspense } from "react";
import { AnalysisScreen } from "@/components/analysis/AnalysisScreen";
import { TopBar } from "@/components/shell/TopBar";
import { Tag } from "@/components/ui";
import { api, getCompany, unwrap } from "@/lib/api/server";
import type { TenderView } from "@/lib/api/types";
import { daysLeft, daysLeftLabel, deadline, inrShort } from "@/lib/format";
import { sourceLabel } from "@/lib/tenders";

export const metadata = { title: "Tender analysis" };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default function AnalysisPage({ params }: PageProps<"/analyses/[id]">) {
  return (
    <>
      <TopBar trail="Bid analysis" back="/bids" />
      <main className="mx-auto max-w-[90rem] px-10 py-10">
        <Suspense fallback={<div className="h-[40rem] animate-pulse rounded-2xl bg-sunken" aria-hidden />}>
          <Analysis params={params} />
        </Suspense>
      </main>
    </>
  );
}

async function Analysis({ params }: { params: PageProps<"/analyses/[id]">["params"] }) {
  const { id } = await params;
  if (!UUID.test(id)) notFound();
  const res = await api.GET("/analyses/{analysis_id}", { params: { path: { analysis_id: id } } });
  if (res.response.status === 404) notFound();
  const analysis = unwrap(res);
  const [tender, company] = await Promise.all([
    api.GET("/tenders/{tender_id}", { params: { path: { tender_id: analysis.tender_id } } }).then(unwrap),
    getCompany(analysis.company_id),
  ]);
  const main = tender.documents.find((d) => d.kind === "main") ?? tender.documents[0];

  return (
    <div className="space-y-8">
      <TenderHeader tender={tender} now={new Date()} />
      <AnalysisScreen
        key={analysis.id}
        initial={analysis}
        mainDocumentId={main?.id ?? null}
        actor={company.contact_name ?? company.name}
        companyId={analysis.company_id}
      />
    </div>
  );
}

function TenderHeader({ tender: t, now }: { tender: TenderView; now: Date }) {
  const value = inrShort(t.value_estimate);
  const emd = inrShort(t.emd_amount);
  const left = t.bid_deadline ? daysLeft(t.bid_deadline, now) : null;
  return (
    <header>
      <div className="flex flex-wrap gap-2">
        <Tag>{sourceLabel(t.source)}</Tag>
        {t.source !== "manual" && <Tag tone="plain">{t.source_ref}</Tag>}
        {value && <Tag tone="plain">Value {value}</Tag>}
        {emd && <Tag tone="plain">EMD {emd}</Tag>}
        {t.bid_deadline && (
          <Tag tone="plain">
            Closes {deadline(t.bid_deadline)}
            {left !== null && ` · ${daysLeftLabel(left)}`}
          </Tag>
        )}
        {t.location && <Tag tone="plain">{t.location}</Tag>}
      </div>
      <h1 className="mt-5 max-w-5xl text-4xl leading-tight font-bold">{t.title}</h1>
      {t.organization && <p className="mt-2 text-lg text-muted">{t.organization}</p>}
    </header>
  );
}
