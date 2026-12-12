import { Check, Circle, Hourglass, LoaderCircle, X } from "lucide-react";
import { Card, CardHeader, cx } from "@/components/ui";
import type { Step, StepState } from "@/lib/analysis";
import type { Connection } from "./useLiveAnalysis";

const ICON: Record<StepState, typeof Check> = {
  done: Check,
  active: LoaderCircle,
  waiting: Hourglass,
  pending: Circle,
  failed: X,
};

const ICON_STYLE: Record<StepState, string> = {
  done: "bg-good-soft text-good",
  active: "bg-accent-soft text-accent [&>svg]:animate-spin",
  waiting: "bg-warn-soft text-warn",
  pending: "bg-sunken text-subtle",
  failed: "bg-bad-soft text-bad",
};

/** The bid graph's progress, step by step. The four checks run in parallel. */
export function AgentSteps({ steps, connection }: { steps: Step[]; connection: Connection }) {
  const firstParallel = steps.findIndex((s) => s.parallel);
  return (
    <Card>
      <CardHeader
        title="Agent steps"
        action={
          connection !== "idle" && (
            <span className="flex items-center gap-2 text-sm text-muted" aria-live="polite">
              <span
                className={cx(
                  "size-2 rounded-full",
                  connection === "open" ? "animate-pulse bg-good" : "bg-warn",
                )}
                aria-hidden
              />
              {connection === "open" ? "Live" : "Reconnecting…"}
            </span>
          )
        }
      />
      <ol className="space-y-1 px-7 pb-7" aria-label="Analysis progress">
        {steps.map((s, i) => {
          const Icon = ICON[s.state];
          return (
            <li key={s.key}>
              {i === firstParallel && (
                <p className="mt-2 mb-1 text-sm text-subtle">Four checks, run at the same time</p>
              )}
              <div className={cx("flex items-center gap-3 py-1.5", s.parallel && "pl-4")}>
                <span
                  className={cx(
                    "flex size-6 shrink-0 items-center justify-center rounded-full",
                    ICON_STYLE[s.state],
                  )}
                >
                  <Icon className="size-3.5" strokeWidth={2.5} aria-hidden />
                </span>
                <span className={cx(s.state === "pending" && "text-muted", s.state === "active" && "font-semibold")}>
                  {s.label}
                </span>
                <span className="sr-only">({s.state})</span>
              </div>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}
