"use client";

// Questions go to the qa_node, which answers only from the tender's own text
// (retrieved chunks) and cites the page; if the text doesn't answer, it says
// so instead of guessing. Then the run pauses for the decision again.
import { type Ref, useState } from "react";
import { Button, Card, CardHeader, PageCite } from "@/components/ui";
import type { Phase, QAItem } from "@/lib/analysis";
import { askQuestion } from "@/lib/api/actions";

export function QAPanel({
  analysisId,
  tenderId,
  qa,
  phase,
  actor,
  onAsked,
  ref,
}: {
  analysisId: string;
  tenderId: string;
  qa: QAItem[];
  phase: Phase;
  actor: string;
  onAsked: () => void;
  /** So "Ask a question" in the recommendation panel can focus the box. */
  ref?: Ref<HTMLTextAreaElement>;
}) {
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState<{ id: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // The pending question is answered once it appears in the stored Q&A.
  const waiting = pending && !qa.some((q) => q.question_id === pending.id) ? pending : null;
  const canAsk = phase === "deciding" && !busy;

  async function ask(e: React.FormEvent) {
    e.preventDefault();
    const text = question.trim();
    if (text.length < 3) return;
    setBusy(true);
    setError(null);
    try {
      const accepted = await askQuestion(analysisId, text, actor);
      setPending({ id: accepted.question_id, text });
      setQuestion("");
      onAsked();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader title="Ask about this tender" subtitle="Answers come from the tender text, with pages." />
      <div className="space-y-5 px-7 pb-7">
        {qa.map((q) => (
          <div key={q.question_id}>
            <p className="font-semibold">{q.question}</p>
            <p className={q.found ? "mt-1" : "mt-1 text-muted"}>
              {q.answer}{" "}
              {q.citations.map((c, i) => (
                <span key={i} className="mr-2">
                  <PageCite tenderId={tenderId} documentId={c.source_document_id} page={c.source_page} quote={c.source_quote} />
                </span>
              ))}
            </p>
            {q.note && <p className="mt-1 text-sm text-subtle">{q.note}</p>}
          </div>
        ))}
        {waiting && (
          <div aria-live="polite">
            <p className="font-semibold">{waiting.text}</p>
            <p className="mt-1 animate-pulse text-muted">Reading the tender…</p>
          </div>
        )}
        <form onSubmit={ask}>
          <label htmlFor="ask" className="sr-only">
            Your question
          </label>
          <textarea
            id="ask"
            ref={ref}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            rows={2}
            maxLength={1000}
            disabled={phase !== "deciding"}
            placeholder={
              phase === "deciding"
                ? "e.g. What is the warranty period?"
                : "You can ask once the analysis is waiting for your decision."
            }
            className="w-full rounded-xl border border-line bg-surface px-4 py-3 placeholder:text-subtle disabled:bg-sunken"
          />
          <div className="mt-3 flex items-center gap-3">
            <Button type="submit" variant="secondary" disabled={!canAsk || question.trim().length < 3}>
              {busy ? "Sending…" : "Ask"}
            </Button>
            {error && (
              <p role="alert" className="text-sm text-bad">
                {error}
              </p>
            )}
          </div>
        </form>
      </div>
    </Card>
  );
}
