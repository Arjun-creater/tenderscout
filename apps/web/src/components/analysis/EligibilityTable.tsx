import { Card, CardHeader, Chip, PageCite, Table, Td, THead, Th, Tr } from "@/components/ui";
import { eligibilityRows, waiverLabel, type CheckResult, type Requirement } from "@/lib/analysis";
import { categoryLabel, checkLook } from "@/lib/status";

/**
 * Every eligibility rule in the tender, how the company fares, and the page it
 * came from. Hover a page link for the exact quote; click it to open the PDF
 * at that page.
 */
export function EligibilityTable({
  tenderId,
  requirements,
  checks,
}: {
  tenderId: string;
  requirements: Requirement[];
  checks: CheckResult[];
}) {
  const { rows, replaced, setAside } = eligibilityRows(requirements, checks);
  const met = rows.filter((r) => r.check?.status === "met").length;

  return (
    <Card className="min-w-0">
      <CardHeader
        title="Eligibility"
        subtitle={rows.length ? `${met} of ${rows.length} rules met` : undefined}
        divided
      />
      {rows.length === 0 ? (
        <p className="px-7 py-8 text-muted">No eligibility rules found yet.</p>
      ) : (
        <Table>
          <THead>
            <Th>Requirement</Th>
            <Th>Your company</Th>
            <Th>Status</Th>
            <Th>Source</Th>
          </THead>
          <tbody>
            {rows.map(({ req, check, conflicts }) => {
              const look = checkLook(check?.status);
              return (
                <Tr key={req.id}>
                  <Td className="min-w-64">
                    <p>{req.text}</p>
                    <p className="mt-1 flex flex-wrap gap-x-3 text-sm text-subtle">
                      <span>{req.id}</span>
                      <span>{categoryLabel(req.category)}</span>
                      {!req.mandatory && <span>Optional</span>}
                      {req.from_corrigendum && <span className="text-accent">From a corrigendum</span>}
                      {req.alternative_group && <span>One of several options: only one is needed</span>}
                      {waiverLabel(req.waived_for) && (
                        <span>Waived for {waiverLabel(req.waived_for)} enterprises with Udyam</span>
                      )}
                    </p>
                    {conflicts.length > 0 && (
                      <p className="mt-2 text-sm font-medium text-warn">
                        Contradicts {conflicts.join(", ")}: ask the buyer which applies
                      </p>
                    )}
                  </Td>
                  <Td className="min-w-56 text-muted">{check?.reason ?? "Not checked"}</Td>
                  <Td>
                    <Chip tone={look.tone}>{look.label}</Chip>
                  </Td>
                  <Td className="whitespace-nowrap">
                    <PageCite
                      tenderId={tenderId}
                      documentId={req.source_document_id}
                      page={req.source_page}
                      quote={req.source_quote}
                    />
                    {req.citation_match === "ocr_fuzzy" && (
                      <p
                        className="mt-1 text-sm text-subtle"
                        title="Scanned page: the quote matched the OCR text closely, with every amount exact"
                      >
                        scanned page, {Math.round(req.citation_similarity ?? 0)}% match
                      </p>
                    )}
                    {req.citation_verified === false && (
                      <p className="mt-1 text-sm text-warn" title="The quote wasn't found word for word in the PDF">
                        quote unverified
                      </p>
                    )}
                  </Td>
                </Tr>
              );
            })}
          </tbody>
        </Table>
      )}
      {setAside.length > 0 && (
        <details className="border-t border-line px-7 py-5">
          <summary className="cursor-pointer font-medium">
            {setAside.length} other option{setAside.length === 1 ? "" : "s"} not needed
          </summary>
          <ul className="mt-3 space-y-3">
            {setAside.map(({ req: r, check }) => (
              <li key={r.id} className="text-muted">
                <span>{r.text}</span>{" "}
                <span className="text-ink">
                  ({check ? checkLook(check.status).label.toLowerCase() : "not checked"}): {r.superseded_reason}
                </span>{" "}
                <PageCite tenderId={tenderId} documentId={r.source_document_id} page={r.source_page} quote={r.source_quote} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {replaced.length > 0 && (
        <details className="border-t border-line px-7 py-5">
          <summary className="cursor-pointer font-medium">
            {replaced.length} rule{replaced.length === 1 ? "" : "s"} replaced (corrigendum or duplicate)
          </summary>
          <ul className="mt-3 space-y-3">
            {replaced.map((r) => (
              <li key={r.id} className="text-muted">
                <span className="line-through">{r.text}</span>{" "}
                <span className="text-ink">
                  → {r.superseded_by}
                  {r.superseded_reason ? `: ${r.superseded_reason}` : ""}
                </span>{" "}
                <PageCite tenderId={tenderId} documentId={r.source_document_id} page={r.source_page} quote={r.source_quote} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}
