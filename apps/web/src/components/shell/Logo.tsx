import { Search } from "lucide-react";
import Link from "next/link";

/** `inverse`: white tile on a dark panel (the login and signup pages). */
export function Logo({ inverse = false }: { inverse?: boolean }) {
  return (
    <Link href="/" className="flex items-center gap-3">
      <span
        className={`grid size-11 place-items-center rounded-xl ${inverse ? "bg-white text-ink" : "bg-ink text-white"}`}
      >
        <Search className="size-5" strokeWidth={2.5} aria-hidden />
      </span>
      <span className="font-display text-2xl font-bold">TenderScout</span>
    </Link>
  );
}
