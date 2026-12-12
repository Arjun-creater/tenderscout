import Link from "next/link";
import { Chip, Table, Td, THead, Th, Tr } from "@/components/ui";
import type { AnalysisSummary } from "@/lib/api/types";
import { daysLeft, daysLeftLabel, inrShort, shortDate, URGENT_DAYS } from "@/lib/format";
import { analysisStateLook, recommendationLook } from "@/lib/status";

export function BidsTable({ analyses, now }: { analyses: AnalysisSummary[]; now: Date }) {
  if (analyses.length === 0) {
    return (
      <p className="px-7 py-10 text-muted">
        No analyses yet. Press Analyse on a matched tender, or upload a tender PDF.
      </p>
    );
  }
  return (
    <Table>
      <THead>
        <Th>Tender</Th>
        <Th>Value</Th>
        <Th>Closes</Th>
        <Th>Agent says</Th>
        <Th>Status</Th>
        <Th>Updated</Th>
      </THead>
      <tbody>
        {analyses.map((a) => {
          const rec = recommendationLook(a.recommendation);
          const state = analysisStateLook(a);
          const left = a.bid_deadline ? daysLeft(a.bid_deadline, now) : null;
          return (
            <Tr key={a.id}>
              <Td className="min-w-72">
                <Link href={`/analyses/${a.id}`} className="font-semibold hover:underline">
                  {a.tender_title}
                </Link>
                {a.organization && <p className="mt-1 text-muted">{a.organization}</p>}
                {a.headline && <p className="mt-2 text-sm text-subtle">{a.headline}</p>}
              </Td>
              <Td className="whitespace-nowrap">{inrShort(a.value_estimate) ?? "—"}</Td>
              <Td className="whitespace-nowrap">
                {a.bid_deadline ? shortDate(a.bid_deadline) : "—"}
                {left !== null && (
                  <p className={left <= URGENT_DAYS ? "text-bad" : "text-muted"}>{daysLeftLabel(left)}</p>
                )}
              </Td>
              <Td className="whitespace-nowrap">
                {a.recommendation ? (
                  <>
                    <Chip tone={rec.tone}>{rec.label}</Chip>
                    {a.score != null && <span className="ml-2 text-muted">{Math.round(a.score)}/100</span>}
                  </>
                ) : (
                  <span className="text-muted">—</span>
                )}
              </Td>
              <Td>
                <Chip tone={state.tone}>{state.label}</Chip>
              </Td>
              <Td className="whitespace-nowrap text-muted">{shortDate(a.updated_at)}</Td>
            </Tr>
          );
        })}
      </tbody>
    </Table>
  );
}
