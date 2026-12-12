import type { ReactNode } from "react";
import { cx } from "./cx";

export function Card({
  children,
  className,
  tone = "default",
}: {
  children: ReactNode;
  className?: string;
  tone?: "default" | "warn" | "dark";
}) {
  return (
    <section
      className={cx(
        "rounded-2xl border",
        tone === "default" && "border-line bg-surface",
        tone === "warn" && "border-warn-line bg-warn-surface",
        tone === "dark" && "border-ink bg-ink text-white",
        className,
      )}
    >
      {children}
    </section>
  );
}

/** A card's title row, with optional controls on the right. */
export function CardHeader({
  title,
  subtitle,
  action,
  divided = false,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  action?: ReactNode;
  divided?: boolean;
}) {
  return (
    <header
      className={cx(
        "flex flex-wrap items-center justify-between gap-3 px-7 py-5",
        divided && "border-b border-line",
      )}
    >
      <div>
        <h2 className="text-xl font-bold">{title}</h2>
        {subtitle && <p className="mt-1 text-muted">{subtitle}</p>}
      </div>
      {action}
    </header>
  );
}
