"use client";

// A Client Component only because it reads the current path to highlight the
// active link; everything else in the shell renders on the server.
import { Archive, Building2, Check, FileText, LayoutGrid, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cx } from "@/components/ui";

const LINKS: Array<{ href: string; label: string; icon: LucideIcon }> = [
  { href: "/", label: "Dashboard", icon: LayoutGrid },
  { href: "/tenders", label: "Tenders", icon: FileText },
  { href: "/bids", label: "My bids", icon: Check },
  { href: "/profile", label: "Company profile", icon: Building2 },
  { href: "/profile#documents", label: "Documents", icon: Archive },
];

export function NavLinks() {
  const path = usePathname();
  return (
    <nav aria-label="Main" className="flex flex-col gap-1">
      {LINKS.map(({ href, label, icon: Icon }) => {
        const active = href === "/" ? path === "/" : !href.includes("#") && path.startsWith(href);
        return (
          <Link
            key={label}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cx(
              "flex items-center gap-4 rounded-xl px-5 py-3.5 text-lg transition-colors",
              active ? "bg-accent-soft font-medium text-accent" : "text-ink hover:bg-sunken",
            )}
          >
            <Icon className="size-5" strokeWidth={1.75} aria-hidden />
            {label}
          </Link>
        );
      })}
    </nav>
  );
}
