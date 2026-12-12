import type { ReactNode } from "react";
import { Card } from "./Card";
import { cx } from "./cx";

/** A dashboard summary card: label, big number, one line of context. */
export function StatCard({
  label,
  value,
  detail,
  tone = "default",
}: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  tone?: "default" | "warn";
}) {
  const warn = tone === "warn";
  return (
    <Card tone={tone} className="px-7 py-6">
      <p className={cx(warn ? "text-warn" : "text-muted")}>{label}</p>
      <p className={cx("mt-2 font-display text-5xl font-bold", warn && "text-warn")}>{value}</p>
      <p className={cx("mt-3 min-h-6", warn ? "font-medium text-warn" : "text-muted")}>
        {detail ?? " "}
      </p>
    </Card>
  );
}
