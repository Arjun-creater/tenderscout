import { severityLabel, type Severity } from "@/lib/status";
import { cx } from "./cx";

const STYLES: Record<Severity, string> = {
  high: "bg-bad-strong text-white",
  medium: "bg-warn-soft text-warn",
  low: "bg-neutral-soft text-neutral",
};

/** Risk severity: a fixed-width badge so risk texts line up. */
export function SeverityBadge({ severity }: { severity: Severity }) {
  return (
    <span
      className={cx(
        "inline-flex h-fit w-[4.5rem] shrink-0 justify-center self-start rounded-md py-1 text-sm font-semibold",
        STYLES[severity],
      )}
    >
      {severityLabel(severity)}
    </span>
  );
}
