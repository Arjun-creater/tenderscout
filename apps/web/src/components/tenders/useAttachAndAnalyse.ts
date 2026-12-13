"use client";

// Attach the tender PDF a person downloaded themselves, wait while it's
// read, start the analysis and open it. Used where TenderScout can't fetch the
// PDF: portals behind a CAPTCHA, a failed download, an unreadable PDF.
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { analyseUploaded, attachTenderPdf, NotATenderError } from "@/lib/api/actions";
import type { Rejected } from "./NotATender";

export type AttachStep = "idle" | "uploading" | "reading" | "starting";

export const ATTACH_LABEL: Record<Exclude<AttachStep, "idle">, string> = {
  uploading: "Uploading…",
  reading: "Reading PDF…",
  starting: "Starting…",
};

export function useAttachAndAnalyse(tenderId: string, companyId: string) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [step, setStep] = useState<AttachStep>("idle");
  const [error, setError] = useState<string | null>(null);
  // The attached PDF didn't look like a tender: the caller shows NotATender.
  const [rejected, setRejected] = useState<Rejected | null>(null);

  async function attach(file: File) {
    setError(null);
    setRejected(null);
    try {
      setStep("uploading");
      const up = await attachTenderPdf(tenderId, file);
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

  /** The hidden file input; render it once, next to the button. */
  const inputProps = {
    ref: input,
    type: "file" as const,
    accept: "application/pdf,.pdf",
    className: "hidden",
    "aria-label": "Tender PDF",
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      e.target.value = ""; // so choosing the same file again still fires onChange
      if (file) void attach(file);
    },
  };

  return {
    step,
    error,
    setError,
    setStep,
    rejected,
    setRejected,
    inputProps,
    pick: () => input.current?.click(),
  };
}
