import { Card, CardHeader, PageCite, SeverityBadge } from "@/components/ui";
import { sortRisks, type Risk } from "@/lib/analysis";

/** Clauses that could hurt a small bidder, most severe first, each with its page. */
export function RiskFlags({ tenderId, risks }: { tenderId: string; risks: Risk[] }) {
  return (
    <Card>
      <CardHeader title="Risk flags" />
      {risks.length === 0 ? (
        <p className="px-7 pb-7 text-muted">No risky clauses flagged.</p>
      ) : (
        <ul className="space-y-5 px-7 pb-7">
          {sortRisks(risks).map((k) => (
            <li key={k.id} className="flex gap-4">
              <SeverityBadge severity={k.severity} />
              <div className="min-w-0">
                <p className="font-semibold">{k.clause}</p>
                <p className="mt-1 text-muted">
                  {k.explanation}{" "}
                  <PageCite tenderId={tenderId} documentId={k.source_document_id} page={k.source_page} quote={k.source_quote} />
                </p>
                {k.citation_verified === false && (
                  <p className="mt-1 text-sm text-warn">The quote wasn&apos;t found in the PDF: check it.</p>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
