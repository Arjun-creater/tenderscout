import { Suspense } from "react";
import { NoCompany } from "@/components/NoCompany";
import { BusinessDetails } from "@/components/profile/BusinessDetails";
import { Documents } from "@/components/profile/Documents";
import { Preferences } from "@/components/profile/Preferences";
import { Projects } from "@/components/profile/Projects";
import { TopBar } from "@/components/shell/TopBar";
import { api, currentCompanyId, getCompany, unwrap } from "@/lib/api/server";
import type { CompanyView } from "@/lib/api/types";

export const metadata = { title: "Company profile" };

/**
 * What the agents know about the company: every eligibility check compares a
 * tender against this page, so the more complete it is, the fewer "check
 * manually" results an analysis gives.
 */
export default function ProfilePage() {
  return (
    <>
      <TopBar trail="Settings / Company profile" />
      <main className="mx-auto max-w-[90rem] px-10 py-10">
        <Suspense fallback={<div className="h-[40rem] animate-pulse rounded-2xl bg-sunken" aria-hidden />}>
          <Profile />
        </Suspense>
      </main>
    </>
  );
}

async function Profile() {
  const id = await currentCompanyId();
  if (id === null) return <NoCompany />;
  const path = { params: { path: { company_id: id } } };
  const [company, docs, projects] = await Promise.all([
    getCompany(id),
    api.GET("/companies/{company_id}/documents", path).then(unwrap),
    api.GET("/companies/{company_id}/projects", path).then(unwrap),
  ]);

  return (
    <div className="space-y-8">
      <Header c={company} />
      <div className="grid items-start gap-6 xl:grid-cols-2">
        <BusinessDetails c={company} />
        <Preferences c={company} />
      </div>
      {/* The sidebar's "Documents" link jumps here; scroll-mt keeps the title in view. */}
      <section id="documents" className="scroll-mt-8">
        <Documents companyId={id} docs={docs} />
      </section>
      <Projects companyId={id} projects={projects} />
    </div>
  );
}

function Header({ c }: { c: CompanyView }) {
  const { percent, missing } = c.completeness;
  const line = [
    c.msme_category && `${c.msme_category.charAt(0).toUpperCase()}${c.msme_category.slice(1)} enterprise`,
    c.state,
    c.founded_year && `since ${c.founded_year}`,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <header className="flex flex-wrap items-end justify-between gap-8">
      <div>
        <p className="text-muted">Company profile</p>
        <h1 className="mt-1 text-5xl font-bold">{c.name}</h1>
        {line && <p className="mt-2 text-lg text-muted">{line}</p>}
      </div>
      <div className="w-full max-w-sm">
        <div className="flex items-baseline justify-between">
          <p className="font-semibold">Profile {percent}% complete</p>
        </div>
        <div
          className="mt-2 h-2 overflow-hidden rounded-full bg-sunken"
          role="progressbar"
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Profile completeness"
        >
          <div className="h-full rounded-full bg-accent" style={{ width: `${percent}%` }} />
        </div>
        {missing.length > 0 && <p className="mt-2 text-sm text-muted">To finish: {missing.join("; ")}.</p>}
      </div>
    </header>
  );
}
