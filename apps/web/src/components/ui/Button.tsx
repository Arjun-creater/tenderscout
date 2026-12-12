import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cx } from "./cx";

type Variant = "primary" | "secondary" | "ghost" | "inverse" | "inverse-outline";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-white hover:bg-accent-hover",
  secondary: "border border-line bg-surface text-ink hover:bg-sunken",
  ghost: "!px-0 !py-0 text-accent underline underline-offset-4 hover:text-accent-hover",
  // On the dark recommendation panel:
  inverse: "bg-white text-ink hover:bg-paper",
  "inverse-outline": "border border-white/25 text-white hover:bg-white/10",
};

export function buttonClass(variant: Variant = "primary", className?: string): string {
  return cx(
    "inline-flex items-center justify-center gap-2 rounded-xl px-5 py-2.5 font-semibold",
    "transition-colors disabled:cursor-not-allowed disabled:opacity-50",
    VARIANTS[variant],
    className,
  );
}

export function Button({
  variant = "primary",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return <button type="button" className={buttonClass(variant, className)} {...props} />;
}

export function ButtonLink({
  href,
  variant = "primary",
  className,
  children,
}: {
  href: string;
  variant?: Variant;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Link href={href} className={buttonClass(variant, className)}>
      {children}
    </Link>
  );
}
