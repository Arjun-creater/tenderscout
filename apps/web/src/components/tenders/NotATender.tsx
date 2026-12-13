"use client";

// Shown when an uploaded PDF didn't look like a tender. The API's check
// (ingestion/tender_check.py) is a word-based heuristic, so it can be wrong:
// the uploader gets the reason and the last word. "Analyse anyway" reads the
// PDF again without the check; "Delete upload" removes it (the whole tender if
// it was their own upload, otherwise just the PDF they attached).
import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui";
import { analyseAnyway, analyseUploaded, deleteDocument, deleteTender } from "@/lib/api/actions";
import type { Rejected } from "@/lib/tenders";

export type { Rejected } from "@/lib/tenders";

type Busy = "idle" | "reading" | "starting" | "deleting";

const BUSY_LABEL: Record<Exclude<Busy, "idle" | "deleting">, string> = {
  reading: "Reading PDF…",
  starting: "Starting…",
};

export function NotATender({
  rejected,
  companyId,
  ownTender,
  onDeleted,
}: {
  rejected: Rejected;
  companyId: string;
  /** The tender itself is the person's upload: deleting removes the tender. */
  ownTender: boolean;
  onDeleted?: () => void;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState<Busy>("idle");
  const [error, setError] = useState<string | null>(null);

  async function anyway() {
    setError(null);
    try {
      setBusy("reading");
      const up = await analyseAnyway(rejected.tenderId, rejected.documentId);
      const id = await analyseUploaded(up, companyId, { onStarting: () => setBusy("starting") });
      router.push(`/analyses/${id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy("idle");
    }
  }

  async function remove() {
    setError(null);
    setBusy("deleting");
    try {
      if (ownTender) await deleteTender(rejected.tenderId);
      else await deleteDocument(rejected.tenderId, rejected.documentId);
      onDeleted?.();
      router.refresh();
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy("idle");
  }

  return (
    <div role="alert" className="max-w-xs space-y-2 text-left">
      <p className="font-semibold text-bad">Not a tender document</p>
      <p className="text-sm text-muted">{rejected.reason}</p>
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" className="px-3 py-1.5" disabled={busy !== "idle"} onClick={anyway}>
          {busy === "reading" || busy === "starting" ? BUSY_LABEL[busy] : "Analyse anyway"}
        </Button>
        <Button variant="ghost" className="px-3 py-1.5" disabled={busy !== "idle"} onClick={remove}>
          <Trash2 className="size-4" aria-hidden />
          {busy === "deleting" ? "Deleting…" : "Delete upload"}
        </Button>
      </div>
      {error && <p className="text-sm text-bad">{error}</p>}
    </div>
  );
}

