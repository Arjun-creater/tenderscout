import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

/** The detail pages' header: back to the dashboard, and where you are. */
export function TopBar({ trail, back = "/" }: { trail: ReactNode; back?: string }) {
  return (
    <header className="border-b border-line bg-surface">
      <div className="mx-auto flex max-w-[90rem] items-center justify-between gap-4 px-10 py-4">
        <Link href={back} className="flex items-center gap-3 font-display text-xl font-bold">
          <ChevronLeft className="size-5" strokeWidth={2.25} aria-hidden />
          TenderScout
        </Link>
        <p className="truncate text-muted">{trail}</p>
      </div>
    </header>
  );
}
