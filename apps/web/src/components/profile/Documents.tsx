"use client";

// Certificates and registrations the checkers compare against a tender.
// Expiry matters more than presence: an ISO certificate that lapses before
// the bid deadline fails the requirement, so status is shown per document,
// and documents an analysis flagged as missing are listed first.
import { Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button, Card, CardHeader, Chip, Field, inputClass, Table, Td, THead, Th, Tr } from "@/components/ui";
import { uploadCompanyDocument } from "@/lib/api/actions";
import { companyDocumentUrl } from "@/lib/api/browser";
import type { DocumentsView, DocumentView } from "@/lib/api/types";
import { longDate } from "@/lib/format";
import { docTypeLabel, documentLook, type DocStatus } from "@/lib/status";
import { useSave } from "./useSave";

const DOC_TYPES = [
  "gst", "pan", "udyam", "iso", "incorporation", "audited_financials", "itr",
  "experience_cert", "oem_authorization", "other",
] as const;

type Draft = { docType: string; replaces?: DocumentView };

export function Documents({ companyId, docs }: { companyId: string; docs: DocumentsView }) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const open = (d: Draft) => {
    setDraft(d);
    requestAnimationFrame(() => document.getElementById("document-form")?.scrollIntoView({ block: "center" }));
  };

  return (
    <Card>
      <CardHeader
        title="Documents"
        subtitle="Certificates the agents check tenders against."
        divided
        action={
          <Button variant="secondary" onClick={() => open({ docType: "iso" })}>
            <Upload className="size-4" aria-hidden />
            Add document
          </Button>
        }
      />

      {docs.missing.length > 0 && (
        <div className="border-b border-warn-line bg-warn-surface px-7 py-5">
          <p className="font-semibold text-warn">Needed by a tender you analysed</p>
          <ul className="mt-3 space-y-3">
            {docs.missing.map((m) => (
              <li key={m.flag_id} className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <p className="font-medium">{docTypeLabel(m.doc_type)}</p>
                  <p className="line-clamp-2 text-sm text-muted" title={m.reason}>
                    {m.reason}
                  </p>
                  {m.analysis_id && (
                    <Link href={`/analyses/${m.analysis_id}`} className="text-sm text-accent underline underline-offset-4">
                      See the analysis
                    </Link>
                  )}
                </div>
                <Button
                  variant="secondary"
                  className="px-4 py-2"
                  onClick={() => {
                    const current = docs.documents.find((d) => d.doc_type === m.doc_type);
                    open({ docType: m.doc_type, replaces: current });
                  }}
                >
                  Upload
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {docs.documents.length === 0 ? (
        <p className="px-7 py-8 text-muted">No documents yet. Start with GST, PAN and Udyam.</p>
      ) : (
        <Table>
          <THead>
            <Th>Document</Th>
            <Th>Issued</Th>
            <Th>Valid until</Th>
            <Th>Status</Th>
            <Th>
              <span className="sr-only">Action</span>
            </Th>
          </THead>
          <tbody>
            {docs.documents.map((d) => {
              const look = d.status === "no_expiry" ? { label: "No expiry", tone: "neutral" as const } : documentLook(d.status as DocStatus, d.days_left);
              return (
                <Tr key={d.id}>
                  <Td>
                    <a href={companyDocumentUrl(companyId, d.id)} target="_blank" rel="noreferrer" className="font-semibold hover:underline">
                      {d.title}
                    </a>
                    <p className="mt-1 text-sm text-muted">
                      {[docTypeLabel(d.doc_type), d.issued_by].filter(Boolean).join(" · ")}
                    </p>
                  </Td>
                  <Td className="whitespace-nowrap text-muted">{d.issued_on ? longDate(d.issued_on) : "—"}</Td>
                  <Td className="whitespace-nowrap">{d.valid_until ? longDate(d.valid_until) : "—"}</Td>
                  <Td>
                    <Chip tone={look.tone}>{look.label}</Chip>
                  </Td>
                  <Td className="text-right">
                    <Button variant="ghost" onClick={() => open({ docType: d.doc_type, replaces: d })}>
                      Replace
                    </Button>
                  </Td>
                </Tr>
              );
            })}
          </tbody>
        </Table>
      )}

      {draft && <DocumentForm key={`${draft.docType}-${draft.replaces?.id}`} companyId={companyId} draft={draft} onDone={() => setDraft(null)} />}
    </Card>
  );
}

function DocumentForm({ companyId, draft, onDone }: { companyId: string; draft: Draft; onDone: () => void }) {
  const { saving, error, setError, save } = useSave();
  const [docType, setDocType] = useState(draft.docType);
  const [title, setTitle] = useState(draft.replaces?.title ?? docTypeLabel(draft.docType));
  const [issuedBy, setIssuedBy] = useState(draft.replaces?.issued_by ?? "");
  const [issuedOn, setIssuedOn] = useState("");
  const [validUntil, setValidUntil] = useState("");
  const [file, setFile] = useState<File | null>(null);

  return (
    <form
      id="document-form"
      className="grid gap-4 border-t border-line px-7 py-6 md:grid-cols-2"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!file) return setError("Choose the file to upload.");
        if (issuedOn && validUntil && validUntil < issuedOn) return setError("Valid until is before the issue date.");
        const ok = await save(() =>
          uploadCompanyDocument(companyId, {
            file,
            doc_type: docType,
            title: title.trim() || docTypeLabel(docType),
            issued_by: issuedBy.trim() || undefined,
            issued_on: issuedOn || undefined,
            valid_until: validUntil || undefined,
            replaces: draft.replaces?.id,
          }),
        );
        if (ok) onDone();
      }}
    >
      <p className="font-semibold md:col-span-2">
        {draft.replaces ? `Replace “${draft.replaces.title}”` : "Add a document"}
        {draft.replaces && <span className="block text-sm font-normal text-muted">The new file and dates take the old one&apos;s place. A copy that&apos;s still valid also clears the “needed” note.</span>}
      </p>
      <Field label="Type">
        <select className={inputClass} value={docType} onChange={(e) => setDocType(e.target.value)} disabled={!!draft.replaces}>
          {DOC_TYPES.map((t) => (
            <option key={t} value={t}>
              {docTypeLabel(t)}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Title">
        <input className={inputClass} value={title} onChange={(e) => setTitle(e.target.value)} maxLength={255} />
      </Field>
      <Field label="Issued by" hint="e.g. TÜV SUD, GST department">
        <input className={inputClass} value={issuedBy} onChange={(e) => setIssuedBy(e.target.value)} maxLength={255} />
      </Field>
      <Field label="File" hint="PDF, PNG or JPEG">
        <input
          className={inputClass}
          type="file"
          accept="application/pdf,image/png,image/jpeg"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
      </Field>
      <Field label="Issued on">
        <input className={inputClass} type="date" value={issuedOn} onChange={(e) => setIssuedOn(e.target.value)} />
      </Field>
      <Field label="Valid until" hint="Blank if it doesn't expire">
        <input className={inputClass} type="date" value={validUntil} onChange={(e) => setValidUntil(e.target.value)} />
      </Field>
      <div className="flex items-center gap-3 md:col-span-2">
        <Button type="submit" disabled={saving}>
          {saving ? "Uploading…" : draft.replaces ? "Replace" : "Upload"}
        </Button>
        <Button variant="secondary" onClick={onDone} disabled={saving}>
          Cancel
        </Button>
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}
          </p>
        )}
      </div>
    </form>
  );
}
