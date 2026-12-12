"use client";

// The agent recommends; the person decides. A decision resumes the LangGraph
// run, which is paused at an interrupt in the human_decision node: "bid"
// goes on to draft the documents, "no bid" ends it. Either way the API
// records who decided, when and why.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Card, Chip, ScoreRing } from "@/components/ui";
import type { MissingDocument, Phase } from "@/lib/analysis";
import { startAnalysis, submitDecision } from "@/lib/api/actions";
import { ATTACH_LABEL, useAttachAndAnalyse } from "@/components/tenders/useAttachAndAnalyse";
import type { AnalysisView } from "@/lib/api/types";
import { longDate } from "@/lib/format";
import { docTypeLabel, recommendationLook } from "@/lib/status";

type Choice = "bid" | "no_bid";

export function RecommendationPanel({
  analysis: a,
  phase,
  missing,
  actor,
  companyId,
  onAccepted,
  onAsk,
}: {
  analysis: AnalysisView;
  phase: Phase;
  missing: MissingDocument[];
  /** Who is deciding: free text until Phase 8 adds accounts. */
  actor: string;
  companyId: string;
  onAccepted: (decision: Choice) => void;
  onAsk: () => void;
}) {
  const rec = recommendationLook(a.recommendation);
  const scored = a.score != null && a.recommendation != null;

  return (
    <Card tone="dark" className="p-9">
      <div className="flex flex-wrap items-center gap-8">
        {scored ? (
          <ScoreRing score={a.score!} />
        ) : (
          <div className="flex size-36 shrink-0 items-center justify-center rounded-full border-8 border-white/10 text-center text-sm text-white/70">
            {phase === "failed" ? "Failed" : "Analysing…"}
          </div>
        )}
        <div className="min-w-64 flex-1">
          <p className="text-sm tracking-widest text-white/70 uppercase">Agent recommendation</p>
          <h2 className="mt-2 text-3xl font-bold">{headline(a, phase)}</h2>
          {a.recommendation && (
            <Chip tone={rec.tone} className="mt-3">
              {rec.label}
            </Chip>
          )}
        </div>
      </div>

      {a.reasons.length > 0 && (
        <ul className="mt-7 list-disc space-y-2 pl-5 text-white/85">
          {a.reasons.slice(0, 4).map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
      {missing.length > 0 && (
        <p className="mt-5 text-white/85">
          Missing: {[...new Set(missing.map((m) => docTypeLabel(m.doc_type)))].join(", ")}.{" "}
          <Link href="/profile#documents" className="underline underline-offset-4">
            Upload in your profile
          </Link>
        </p>
      )}

      <div className="mt-8 border-t border-white/15 pt-7">
        <Actions a={a} phase={phase} actor={actor} companyId={companyId} onAccepted={onAccepted} onAsk={onAsk} />
      </div>

      <p className="mt-6 text-sm text-white/50">
        {a.model_name} · prompts {a.prompt_version}. The score informs; you decide.
      </p>
    </Card>
  );
}

function headline(a: AnalysisView, phase: Phase): string {
  if (phase === "failed") return "The analysis failed";
  if (a.headline) return a.headline;
  return phase === "queued" ? "Waiting for a worker…" : "The agents are reading the tender…";
}

function Actions({
  a,
  phase,
  actor,
  companyId,
  onAccepted,
  onAsk,
}: {
  a: AnalysisView;
  phase: Phase;
  actor: string;
  companyId: string;
  onAccepted: (d: Choice) => void;
  onAsk: () => void;
}) {
  const [choice, setChoice] = useState<Choice | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (a.decision) {
    return (
      <p className="text-white/85">
        <span className="font-semibold text-white">You decided: {a.decision === "bid" ? "Bid" : "No bid"}</span>
        {a.decided_by && ` · ${a.decided_by}`}
        {a.decided_at && ` · ${longDate(a.decided_at)}`}
        {a.decision_note && <span className="mt-2 block italic">“{a.decision_note}”</span>}
        {phase === "drafting" && <span className="mt-2 block">Drafting the bid documents…</span>}
      </p>
    );
  }

  if (phase === "failed") {
    return <Failed a={a} companyId={companyId} />;
  }

  if (phase !== "deciding") {
    return (
      <p className="text-white/70">
        {phase === "answering"
          ? "Answering your question. The buttons come back when it's done."
          : "Bid / No bid appear when the agents finish."}
      </p>
    );
  }

  if (choice) {
    return (
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await submitDecision(a.id, choice, actor, note.trim() || null);
            onAccepted(choice);
          });
        }}
      >
        <p className="font-semibold">
          {choice === "bid"
            ? "Record your decision to bid? The agents will draft the bid documents and a compliance checklist."
            : "Record your decision not to bid?"}
        </p>
        <label className="mt-4 block text-sm text-white/70" htmlFor="decision-note">
          Note (optional): why, for your team and for later
        </label>
        <textarea
          id="decision-note"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={2000}
          rows={2}
          className="mt-2 w-full rounded-xl border border-white/20 bg-white/5 px-4 py-3 text-white placeholder:text-white/40"
        />
        <div className="mt-4 flex flex-wrap gap-3">
          <Button type="submit" variant="inverse" disabled={busy}>
            {busy ? "Saving…" : choice === "bid" ? "Confirm: bid" : "Confirm: no bid"}
          </Button>
          <Button variant="inverse-outline" disabled={busy} onClick={() => setChoice(null)}>
            Cancel
          </Button>
        </div>
        {error && <p role="alert" className="mt-3 text-bad-soft">{error}</p>}
      </form>
    );
  }

  return (
    <div className="flex max-w-md flex-col gap-3">
      <Button variant="inverse" onClick={() => setChoice("bid")}>
        Bid: draft documents
      </Button>
      <div className="grid grid-cols-2 gap-3">
        <Button variant="inverse-outline" onClick={() => setChoice("no_bid")}>
          No bid
        </Button>
        <Button variant="inverse-outline" onClick={onAsk}>
          Ask a question
        </Button>
      </div>
    </div>
  );
}

/** A failed run: try again, or attach the tender PDF if that was the problem. */
function Failed({ a, companyId }: { a: AnalysisView; companyId: string }) {
  const router = useRouter();
  const attach = useAttachAndAnalyse(a.tender_id, companyId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const attaching = attach.step !== "idle";

  async function again() {
    setBusy(true);
    setError(null);
    try {
      router.push(`/analyses/${await startAnalysis(a.tender_id, companyId)}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div>
      <p className="text-white/85">{a.error ?? "Something went wrong."}</p>
      <div className="mt-4 flex flex-wrap gap-3">
        <input {...attach.inputProps} />
        <Button variant="inverse" disabled={busy || attaching} onClick={again}>
          {busy ? "Starting…" : "Run the analysis again"}
        </Button>
        <Button variant="inverse-outline" disabled={busy || attaching} onClick={attach.pick}>
          {attaching ? ATTACH_LABEL[attach.step as keyof typeof ATTACH_LABEL] : "Attach the tender PDF"}
        </Button>
      </div>
      {(error ?? attach.error) && (
        <p role="alert" className="mt-3 text-bad-soft">
          {error ?? attach.error}
        </p>
      )}
    </div>
  );
}
