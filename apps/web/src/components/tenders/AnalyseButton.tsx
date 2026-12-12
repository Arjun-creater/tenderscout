"use client";

// Eligibility is checked on demand: the daily matching only ranks tenders,
// and a full bid analysis (several LLM calls) runs when someone asks for it.
//
// The analysis reads the tender's text, so it needs the PDF. Portal listings
// often arrive without it (the document may sit behind a login): then the
// button asks for the PDF, attaches it, waits while it's read, and analyses.
import { Paperclip } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Button, ButtonLink } from "@/components/ui";
import { analyseUploaded, attachTenderPdf, startAnalysis } from "@/lib/api/actions";

export type PdfStatus = "none" | "processing" | "parsed" | "failed";

type Step = "idle" | "uploading" | "reading" | "starting";

const BUSY_LABEL: Record<Exclude<Step, "idle">, string> = {
  uploading: "Uploading…",
  reading: "Reading PDF…",
  starting: "Starting…",
};

export function AnalyseButton({
  tenderId,
  companyId,
  analysisId,
  pdfStatus,
}: {
  tenderId: string;
  companyId: string;
  /** The latest analysis of this tender, if any: then the button opens it instead. */
  analysisId?: string | null;
  pdfStatus: PdfStatus;
}) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [step, setStep] = useState<Step>("idle");
  const [error, setError] = useState<string | null>(null);

  if (analysisId) {
    return (
      <ButtonLink href={`/analyses/${analysisId}`} variant="ghost">
        Open
      </ButtonLink>
    );
  }

  async function run(work: () => Promise<string>) {
    setError(null);
    try {
      router.push(`/analyses/${await work()}`);
    } catch (e) {
      setError((e as Error).message);
      setStep("idle");
    }
  }

  const needsPdf = pdfStatus === "none" || pdfStatus === "failed";
  const label =
    step !== "idle" ? BUSY_LABEL[step] : needsPdf ? "Add PDF" : pdfStatus === "processing" ? "Reading PDF…" : "Analyse";

  return (
    <div className="flex flex-col items-start gap-1">
      {needsPdf && (
        <input
          ref={input}
          type="file"
          accept="application/pdf,.pdf"
          className="hidden"
          aria-label="Tender PDF"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (!file) return;
            void run(async () => {
              setStep("uploading");
              const up = await attachTenderPdf(tenderId, file);
              return analyseUploaded(up, companyId, {
                onReading: () => setStep("reading"),
                onStarting: () => setStep("starting"),
              });
            });
          }}
        />
      )}
      <Button
        variant="secondary"
        className="px-4 py-2"
        disabled={step !== "idle" || pdfStatus === "processing"}
        title={
          needsPdf
            ? pdfStatus === "failed"
              ? "The PDF couldn't be read. Attach a text-based copy to analyse this tender."
              : "This tender came without its PDF. Attach it to analyse the tender."
            : pdfStatus === "processing"
              ? "The PDF is being read. Reload in a minute."
              : undefined
        }
        onClick={() =>
          needsPdf
            ? input.current?.click()
            : void run(() => {
                setStep("starting");
                return startAnalysis(tenderId, companyId);
              })
        }
      >
        {needsPdf && step === "idle" && <Paperclip className="size-4" aria-hidden />}
        {label}
      </Button>
      {needsPdf && step === "idle" && !error && (
        <p className="max-w-48 text-sm text-subtle">
          {pdfStatus === "failed" ? "PDF unreadable" : "No PDF yet"}
        </p>
      )}
      {error && (
        <p role="alert" className="max-w-48 text-sm text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
