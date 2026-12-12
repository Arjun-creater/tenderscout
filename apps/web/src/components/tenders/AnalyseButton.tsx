"use client";

// Eligibility is checked on demand: the daily matching only ranks tenders,
// and a full bid analysis (several LLM calls) runs when someone asks for it.
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, ButtonLink } from "@/components/ui";
import { startAnalysis } from "@/lib/api/actions";

export function AnalyseButton({
  tenderId,
  companyId,
  analysisId,
}: {
  tenderId: string;
  companyId: string;
  /** The latest analysis of this tender, if any: then the button opens it instead. */
  analysisId?: string | null;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (analysisId) {
    return (
      <ButtonLink href={`/analyses/${analysisId}`} variant="ghost">
        Open
      </ButtonLink>
    );
  }

  async function analyse() {
    setBusy(true);
    setError(null);
    try {
      router.push(`/analyses/${await startAnalysis(tenderId, companyId)}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col items-start gap-1">
      <Button variant="secondary" onClick={analyse} disabled={busy} className="px-4 py-2">
        {busy ? "Starting…" : "Analyse"}
      </Button>
      {error && (
        <p role="alert" className="max-w-48 text-sm text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
