"use client";

// The analysis screen. The server renders it with the analysis as stored;
// from then on useLiveAnalysis keeps it current while the agents work.
import { useRef } from "react";
import { phase as phaseOf, results, steps } from "@/lib/analysis";
import type { AnalysisView } from "@/lib/api/types";
import { AgentSteps } from "./AgentSteps";
import { BidOutputs } from "./BidOutputs";
import { EligibilityTable } from "./EligibilityTable";
import { QAPanel } from "./QAPanel";
import { RecommendationPanel } from "./RecommendationPanel";
import { RiskFlags } from "./RiskFlags";
import { useLiveAnalysis } from "./useLiveAnalysis";

export function AnalysisScreen({
  initial,
  mainDocumentId,
  actor,
  companyId,
}: {
  initial: AnalysisView;
  mainDocumentId: string | null;
  actor: string;
  companyId: string;
}) {
  const { analysis: a, setAnalysis, seen, started, connection } = useLiveAnalysis(initial);
  const askBox = useRef<HTMLTextAreaElement>(null);
  const p = phaseOf(a);
  const r = results(a);

  return (
    <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_24rem]">
      <div className="min-w-0 space-y-6">
        <RecommendationPanel
          analysis={a}
          phase={p}
          missing={r.missing}
          actor={actor}
          companyId={companyId}
          // The API has accepted it and moved the run to "running": show that
          // now, which also opens the live stream for the drafting steps.
          onAccepted={(decision) => setAnalysis({ ...a, status: "running", decision, decided_by: actor })}
          onAsk={() => {
            askBox.current?.scrollIntoView({ behavior: "smooth", block: "center" });
            askBox.current?.focus({ preventScroll: true });
          }}
        />
        <EligibilityTable tenderId={a.tender_id} requirements={r.requirements} checks={r.checks} />
        <BidOutputs tenderId={a.tender_id} documentId={mainDocumentId} checklist={r.checklist} drafts={r.drafts} />
      </div>
      <div className="space-y-6">
        <AgentSteps steps={steps(a, seen, started)} connection={connection} />
        <RiskFlags tenderId={a.tender_id} risks={r.risks} />
        <QAPanel
          ref={askBox}
          analysisId={a.id}
          tenderId={a.tender_id}
          qa={r.qa}
          phase={p}
          actor={actor}
          onAsked={() => setAnalysis({ ...a, status: "running" })}
        />
      </div>
    </div>
  );
}
