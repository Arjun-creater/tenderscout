import { Suspense } from "react";
import { NoCompany } from "@/components/NoCompany";
import { AnalyseButton } from "@/components/tenders/AnalyseButton";
import { DeleteTenderButton } from "@/components/tenders/DeleteTenderButton";
import { SearchBox } from "@/components/tenders/SearchBox";
import { UploadTender } from "@/components/tenders/UploadTender";
import { Card, Table, Tag, Td, THead, Th, Tr } from "@/components/ui";
import { api, currentCompanyId, unwrap } from "@/lib/api/server";
import type { TenderView } from "@/lib/api/types";
import { daysLeft, daysLeftLabel, inrShort, shortDate, URGENT_DAYS } from "@/lib/format";
import { latestPerTender, rejectedOf, tenderLine } from "@/lib/tenders";

export const metadata = { title: "Tenders" };

type SearchParams = PageProps<"/tenders">["searchParams"];

/**
 * Keyword search over every open tender, not just the matched ones: the
 * matching agent can miss a tender, and then you can still find and analyse it.
 * Your company's own uploads are listed too; they are private to you.
 */
export default function TendersPage({ searchParams }: PageProps<"/tenders">) {
  return (
    <div className="space-y-8">
      <div className="space-y-2">
        <h1 className="text-5xl font-bold">Tenders</h1>
        <p className="max-w-3xl text-muted">
          Every open tender TenderScout has, not filtered by your profile: those fetched each morning
          from GeM&apos;s public listing, plus PDFs your company uploaded (only your company sees
          those). The dashboard shows only the ones matched to you.
        </p>
      </div>
      <Suspense fallback={<div className="h-96 animate-pulse rounded-2xl bg-sunken" aria-hidden />}>
        <Results searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

async function Results({ searchParams }: { searchParams: SearchParams }) {
  const companyId = await currentCompanyId();
  if (companyId === null) return <NoCompany />;
  const raw = (await searchParams).q;
  const q = (Array.isArray(raw) ? raw[0] : raw)?.trim() ?? "";

  const [tenders, analyses] = await Promise.all([
    api.GET("/tenders", { params: { query: { q, limit: 100 } } }).then(unwrap),
    api
      .GET("/companies/{company_id}/analyses", {
        params: { path: { company_id: companyId }, query: { limit: 200 } },
      })
      .then(unwrap),
  ]);
  const analysed = new Map(latestPerTender(analyses).map((a) => [a.tender_id, a.id]));
  const now = new Date();

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <SearchBox defaultValue={q} className="w-full max-w-xl" />
        <UploadTender companyId={companyId} />
      </div>
      <Card>
        <p className="px-7 py-5 text-muted" aria-live="polite">
          {q ? `${tenders.length} open tender${tenders.length === 1 ? "" : "s"} for “${q}”` : `${tenders.length} open tenders, closing soonest first`}
        </p>
        {tenders.length === 0 ? (
          <p className="border-t border-line px-7 py-10 text-muted">
            Nothing found. Every word must appear in the title, buyer, category, place or
            reference. Have the PDF? Upload it instead.
          </p>
        ) : (
          <Table>
            <THead>
              <Th>Tender</Th>
              <Th>Value</Th>
              <Th>EMD</Th>
              <Th>Closes</Th>
              <Th>
                <span className="sr-only">Action</span>
              </Th>
            </THead>
            <tbody>
              {tenders.map((t) => (
                <TenderRow key={t.id} t={t} companyId={companyId} analysisId={analysed.get(t.id)} now={now} />
              ))}
            </tbody>
          </Table>
        )}
      </Card>
    </>
  );
}

function TenderRow({
  t,
  companyId,
  analysisId,
  now,
}: {
  t: TenderView;
  companyId: string;
  analysisId?: string;
  now: Date;
}) {
  const left = t.bid_deadline ? daysLeft(t.bid_deadline, now) : null;
  return (
    <Tr>
      <Td className="min-w-72">
        <p className="font-semibold">
          {t.source_url ? (
            <a href={t.source_url} target="_blank" rel="noreferrer" className="hover:underline">
              {t.title}
            </a>
          ) : (
            t.title
          )}
        </p>
        <p className="mt-1 text-muted">{tenderLine(t)}</p>
        {t.owned ? (
          <p className="mt-2">
            <Tag tone="plain">Your upload · only your company sees it</Tag>
          </p>
        ) : (
          t.source !== "manual" && <p className="mt-1 text-sm text-subtle">{t.source_ref}</p>
        )}
      </Td>
      <Td className="whitespace-nowrap">{inrShort(t.value_estimate) ?? "—"}</Td>
      <Td className="whitespace-nowrap">{inrShort(t.emd_amount) ?? "—"}</Td>
      <Td className="whitespace-nowrap">
        {t.bid_deadline ? shortDate(t.bid_deadline) : "—"}
        {left !== null && (
          <p className={left <= URGENT_DAYS ? "text-bad" : "text-muted"}>{daysLeftLabel(left)}</p>
        )}
      </Td>
      <Td className="text-right">
        <div className="flex flex-col items-end gap-2">
          <AnalyseButton
            tenderId={t.id}
            companyId={companyId}
            analysisId={analysisId}
            pdfStatus={t.pdf_status}
            source={t.source}
            rejected={rejectedOf(t)}
            // Its only PDF was rejected: "Delete upload" there removes the tender.
            ownTender={t.owned && (t.documents?.length ?? 0) <= 1}
            align="end"
          />
          {t.owned && t.pdf_status !== "rejected" && <DeleteTenderButton tenderId={t.id} title={t.title} />}
        </div>
      </Td>
    </Tr>
  );
}
