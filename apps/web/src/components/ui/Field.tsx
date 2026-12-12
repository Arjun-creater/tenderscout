import type { ReactNode } from "react";
import { cx } from "./cx";

export const inputClass =
  "w-full rounded-xl border border-line bg-surface px-4 py-2.5 placeholder:text-subtle disabled:bg-sunken";

/** A labelled form field with an optional hint under it. */
export function Field({
  label,
  hint,
  children,
  className,
}: {
  label: string;
  hint?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={cx("block", className)}>
      <span className="text-sm font-semibold text-muted">{label}</span>
      <div className="mt-1.5">{children}</div>
      {hint && <span className="mt-1 block text-sm text-subtle">{hint}</span>}
    </label>
  );
}
