"use client";

// Eligibility is checked on demand: the daily matching only ranks tenders,
// and a full bid analysis (several LLM calls) runs when someone asks for it.
//
// The analysis reads the tender's text, so it needs the PDF:
// - "parsed": stored and read already → Analyse.
// - "available": the portal serves it publicly (GeM) → Analyse; the worker
//   downloads and reads it as the first step.
// - "none" / "failed": we can't fetch it (CAPTCHA portal, no link, unreadable)
//   → Attach PDF: the person attaches the copy they downloaded.
// - "rejected": the PDF someone uploaded didn't look like a tender. Its
//   uploader sees why, with "Analyse anyway" / "Delete upload" (NotATender);
//   anyone else can attach the right PDF.
import { Paperclip } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, ButtonLink } from "@/components/ui";
import { startAnalysis } from "@/lib/api/actions";
import type { MatchView } from "@/lib/api/types";
import { attachHint, sourceLabel } from "@/lib/tenders";
import { NotATender, type Rejected } from "./NotATender";
import { ATTACH_LABEL, useAttachAndAnalyse } from "./useAttachAndAnalyse";

export type PdfStatus = MatchView["pdf_status"];

export function AnalyseButton({
  tenderId,
  companyId,
  analysisId,
  pdfStatus,
  source,
  rejected,
  ownTender = false,
  align = "start",
}: {
  tenderId: string;
  companyId: string;
  /** The latest analysis of this tender, if any: then the button opens it instead. */
  analysisId?: string | null;
  pdfStatus: PdfStatus;
  source: string;
  /** The person's own rejected PDF on this tender, if there is one. */
  rejected?: Rejected | null;
  /** The tender is the person's own upload. */
  ownTender?: boolean;
  /** "end" in a right-aligned column (Tenders page), so the button and its hint line up there. */
  align?: "start" | "end";
}) {
  const router = useRouter();
  const attach = useAttachAndAnalyse(tenderId, companyId);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (analysisId) {
    return (
      <ButtonLink href={`/analyses/${analysisId}`} variant="secondary" className="px-4 py-2">
        Open
      </ButtonLink>
    );
  }

  const column = align === "end" ? "flex flex-col items-end gap-1 text-right" : "flex flex-col items-start gap-1";
  const shown = attach.rejected ?? rejected;
  if (shown) {
    return (
      <NotATender
        rejected={shown}
        companyId={companyId}
        ownTender={ownTender && shown.tenderId === tenderId && !attach.rejected}
        onDeleted={() => attach.setRejected(null)}
      />
    );
  }

  if (pdfStatus === "none" || pdfStatus === "failed" || pdfStatus === "rejected") {
    const busy = attach.step !== "idle";
    return (
      <div className={column}>
        <input {...attach.inputProps} />
        <Button variant="secondary" className="px-4 py-2" disabled={busy} onClick={attach.pick}>
          {!busy && <Paperclip className="size-4" aria-hidden />}
          {busy ? ATTACH_LABEL[attach.step as keyof typeof ATTACH_LABEL] : "Attach PDF"}
        </Button>
        {attach.error ? (
          <p role="alert" className="max-w-48 text-sm text-bad">
            {attach.error}
          </p>
        ) : (
          <p className="max-w-48 text-sm text-subtle">{attachHint(source, pdfStatus)}</p>
        )}
      </div>
    );
  }

  async function analyse() {
    setStarting(true);
    setError(null);
    try {
      router.push(`/analyses/${await startAnalysis(tenderId, companyId)}`);
    } catch (e) {
      setError((e as Error).message);
      setStarting(false);
    }
  }

  const reading = pdfStatus === "processing";
  return (
    <div className={column}>
      <Button
        variant="secondary"
        className="px-4 py-2"
        disabled={starting || reading}
        onClick={analyse}
        title={
          pdfStatus === "available"
            ? `The tender PDF is downloaded from ${sourceLabel(source)} first`
            : reading
              ? "The PDF is being read. Reload in a minute."
              : undefined
        }
      >
        {starting ? "Starting…" : reading ? "Reading PDF…" : "Analyse"}
      </Button>
      {error && (
        <p role="alert" className="max-w-48 text-sm text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
