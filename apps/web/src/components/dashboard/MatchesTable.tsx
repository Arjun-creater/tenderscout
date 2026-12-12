import { AnalyseButton } from "@/components/tenders/AnalyseButton";
import { Chip, Table, Td, THead, Th, Tr } from "@/components/ui";
import type { MatchView } from "@/lib/api/types";
import { daysLeft, daysLeftLabel, inrShort, shortDate, URGENT_DAYS } from "@/lib/format";
import { eligibilityTone, type EligibilityStatus } from "@/lib/status";
import { matchPercent, tenderLine } from "@/lib/tenders";

export function MatchesTable({
  matches,
  companyId,
  now,
  empty,
}: {
  matches: MatchView[];
  companyId: string;
  now: Date;
  empty: string;
}) {
  if (matches.length === 0) {
    return <p className="px-7 py-10 text-muted">{empty}</p>;
  }
  return (
    <Table>
      <THead>
        <Th>Tender</Th>
        <Th>Value</Th>
        <Th>Closes</Th>
        <Th>Match</Th>
        <Th>Eligibility</Th>
      </THead>
      <tbody>
        {matches.map((m) => (
          <MatchRow key={m.tender_id} m={m} companyId={companyId} now={now} />
        ))}
      </tbody>
    </Table>
  );
}

function MatchRow({ m, companyId, now }: { m: MatchView; companyId: string; now: Date }) {
  const pct = matchPercent(m);
  const left = m.bid_deadline ? daysLeft(m.bid_deadline, now) : null;
  return (
    <Tr>
      <Td className="min-w-72">
        <p className="font-semibold">{m.title}</p>
        <p className="mt-1 text-muted">{tenderLine(m)}</p>
        {m.reason && (
          <p className="mt-2 line-clamp-2 max-w-xl text-sm text-subtle" title={m.reason}>
            {m.reason}
          </p>
        )}
      </Td>
      <Td className="whitespace-nowrap">{inrShort(m.value_estimate) ?? "—"}</Td>
      <Td className="whitespace-nowrap">
        {m.bid_deadline ? shortDate(m.bid_deadline) : "—"}
        {left !== null && (
          <p className={left <= URGENT_DAYS ? "text-bad" : "text-muted"}>{daysLeftLabel(left)}</p>
        )}
      </Td>
      <Td className="font-semibold" title="How well the tender fits your profile, scored by the matching agent">
        {pct === null ? "—" : `${pct}%`}
      </Td>
      <Td className="space-y-3">
        <Chip tone={eligibilityTone(m.eligibility.status as EligibilityStatus)}>
          {m.eligibility.label}
        </Chip>
        <AnalyseButton
          tenderId={m.tender_id}
          companyId={companyId}
          analysisId={m.eligibility.analysis_id}
          pdfStatus={m.pdf_status}
          source={m.source}
        />
      </Td>
    </Tr>
  );
}
