"use client";

// Manual upload is a first-class path (many tenders reach MSMEs as a PDF on
// WhatsApp or email). Upload → wait while the worker reads it → start the
// analysis → open it. The file goes straight from the browser to the API,
// not through Next.js, so tender PDFs aren't limited by Next's request size cap.
//
// The upload is private to your company. If it doesn't look like a tender,
// NotATender says why and offers "Analyse anyway" or "Delete upload".
import { Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Button } from "@/components/ui";
import { analyseUploaded, NotATenderError, uploadTender } from "@/lib/api/actions";
import { NotATender, type Rejected } from "./NotATender";

type Step = "idle" | "uploading" | "reading" | "starting";

const STEP_LABEL: Record<Step, string> = {
  idle: "Upload tender PDF",
  uploading: "Uploading…",
  reading: "Reading the PDF…",
  starting: "Starting analysis…",
};

export function UploadTender({ companyId }: { companyId: string }) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [step, setStep] = useState<Step>("idle");
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState<Rejected | null>(null);

  async function upload(file: File) {
    setError(null);
    setRejected(null);
    try {
      setStep("uploading");
      // A file uploaded before (same bytes) comes back as a duplicate, often already parsed.
      const up = await uploadTender(file);
      const id = await analyseUploaded(up, companyId, {
        onReading: () => setStep("reading"),
        onStarting: () => setStep("starting"),
      });
      router.push(`/analyses/${id}`);
    } catch (e) {
      if (e instanceof NotATenderError) {
        setRejected({ tenderId: e.tenderId, documentId: e.documentId, reason: e.message });
      } else {
        setError((e as Error).message);
      }
      setStep("idle");
    }
  }

  return (
    <div className="flex flex-col items-end gap-1">
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        className="hidden"
        aria-label="Tender PDF"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = ""; // so choosing the same file again still fires onChange
          if (file) void upload(file);
        }}
      />
      <Button onClick={() => input.current?.click()} disabled={step !== "idle"}>
        <Upload className="size-4" strokeWidth={2.25} aria-hidden />
        <span aria-live="polite">{STEP_LABEL[step]}</span>
      </Button>
      {error && (
        <p role="alert" className="max-w-xs text-right text-sm text-bad">
          {error}
        </p>
      )}
      {rejected && (
        <NotATender rejected={rejected} companyId={companyId} ownTender onDeleted={() => setRejected(null)} />
      )}
    </div>
  );
}
