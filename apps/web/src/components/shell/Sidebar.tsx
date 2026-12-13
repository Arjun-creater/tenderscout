import { Suspense } from "react";
import { CompanyCard, CompanyCardSkeleton } from "./CompanyCard";
import { Logo } from "./Logo";
import { LogoutButton } from "./LogoutButton";
import { NavLinks } from "./NavLinks";

export function Sidebar() {
  return (
    <aside className="sticky top-0 flex h-screen w-64 shrink-0 flex-col border-r border-line bg-surface/60 px-4 py-8">
      <div className="px-2">
        <Logo />
      </div>
      <div className="mt-10">
        <NavLinks />
      </div>
      <div className="mt-auto space-y-2">
        <Suspense fallback={<CompanyCardSkeleton />}>
          <CompanyCard />
        </Suspense>
        <LogoutButton />
      </div>
    </aside>
  );
}
