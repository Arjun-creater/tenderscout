import Link from "next/link";
import type { ReactNode } from "react";
import { cx } from "./cx";

/** A filter toggle ("All 7", "Eligible", "Closing soon"): a link, so filters live in the URL. */
export function FilterPill({
  href,
  active,
  children,
}: {
  href: string;
  active: boolean;
  children: ReactNode;
}) {
  return (
    <Link
      href={href}
      scroll={false}
      aria-current={active ? "true" : undefined}
      className={cx(
        "rounded-full border px-5 py-2 font-medium transition-colors",
        active ? "border-ink bg-ink text-white" : "border-line bg-surface text-ink hover:bg-sunken",
      )}
    >
      {children}
    </Link>
  );
}

/** A tag such as a service category or a state. */
export function Tag({ children, tone = "accent" }: { children: ReactNode; tone?: "accent" | "plain" }) {
  return (
    <span
      className={cx(
        "inline-flex items-center rounded-full px-4 py-1.5 font-medium",
        tone === "accent" ? "bg-accent-soft text-accent" : "bg-sunken text-ink",
      )}
    >
      {children}
    </span>
  );
}
