"use client";

// After a decision to bid: the compliance checklist and the drafted
// documents. Drafts are starting points: [FILL: …] gaps, facts the agent
// couldn't back with company data, and claims that contradict the analysis
// are all listed above each draft, so nobody submits one unread.
import { useState } from "react";
import { Button, Card, CardHeader, Chip, PageCite, Table, Td, THead, Th, Tr } from "@/components/ui";
import type { ChecklistItem, Draft } from "@/lib/analysis";
import { checklistLook } from "@/lib/status";

export function BidOutputs({
  tenderId,
  documentId,
  checklist,
  drafts,
}: {
  tenderId: string;
  /** The main tender document, for the checklist's page links. */
  documentId: string | null;
  checklist: ChecklistItem[];
  drafts: Draft[];
}) {
  return (
    <>
      {checklist.length > 0 && (
        <Card className="min-w-0">
          <CardHeader title="Compliance checklist" subtitle="What to arrange before you submit." divided />
          <Table>
            <THead>
              <Th>Item</Th>
              <Th>Status</Th>
              <Th>What to do</Th>
              <Th>Source</Th>
            </THead>
            <tbody>
              {checklist.map((c) => {
                const look = checklistLook(c.status);
                return (
                  <Tr key={c.id}>
                    <Td className="min-w-64">{c.item}</Td>
                    <Td>
                      <Chip tone={look.tone}>{look.label}</Chip>
                    </Td>
                    <Td className="min-w-56 text-muted">{c.action ?? "—"}</Td>
                    <Td className="whitespace-nowrap">
                      {c.source_page ? (
                        <PageCite tenderId={tenderId} documentId={documentId} page={c.source_page} />
                      ) : (
                        "—"
                      )}
                    </Td>
                  </Tr>
                );
              })}
            </tbody>
          </Table>
        </Card>
      )}
      {drafts.length > 0 && (
        <Card>
          <CardHeader title="Draft documents" subtitle="Review and complete each one before use." />
          <div className="space-y-4 px-7 pb-7">
            {drafts.map((d) => (
              <DraftView key={d.title} d={d} />
            ))}
          </div>
        </Card>
      )}
    </>
  );
}

function DraftView({ d }: { d: Draft }) {
  const [copied, setCopied] = useState(false);
  const issues = d.compliance_issues ?? [];
  const unsupported = d.unsupported_facts ?? [];
  return (
    <details className="rounded-xl border border-line">
      <summary className="flex cursor-pointer flex-wrap items-center gap-3 px-5 py-4 font-semibold">
        {d.title}
        {issues.length > 0 && <Chip tone="bad">{issues.length} overclaim{issues.length === 1 ? "" : "s"}</Chip>}
        {d.placeholders.length > 0 && <Chip tone="warn">{d.placeholders.length} to fill</Chip>}
      </summary>
      <div className="space-y-4 border-t border-line px-5 py-4">
        {issues.length > 0 && (
          <Notes tone="text-bad" title="Claims the analysis doesn't support (fix before sending)" items={issues} />
        )}
        {unsupported.length > 0 && (
          <Notes tone="text-warn" title="Facts not found in your company data" items={unsupported} />
        )}
        <div className="flex justify-end">
          <Button
            variant="ghost"
            onClick={() =>
              void navigator.clipboard.writeText(d.body).then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 2000);
              })
            }
          >
            {copied ? "Copied" : "Copy text"}
          </Button>
        </div>
        <pre className="overflow-x-auto rounded-lg bg-sunken p-4 font-sans text-sm whitespace-pre-wrap">{d.body}</pre>
      </div>
    </details>
  );
}

function Notes({ tone, title, items }: { tone: string; title: string; items: string[] }) {
  return (
    <div>
      <p className={`font-semibold ${tone}`}>{title}</p>
      <ul className="mt-1 list-disc pl-5 text-muted">
        {items.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    </div>
  );
}
