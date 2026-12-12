import { api, currentCompanyId, unwrap } from "@/lib/api/server";

/** The company at the bottom of the sidebar. Streams in (it reads the API). */
export async function CompanyCard() {
  const id = await currentCompanyId();
  const c = unwrap(await api.GET("/companies/{company_id}", { params: { path: { company_id: id } } }));
  const line = [c.sectors[0], c.state].filter(Boolean).join(" · ");
  return (
    <div className="rounded-2xl bg-sunken px-6 py-5">
      <p className="font-semibold">{c.name}</p>
      {line && <p className="mt-1 text-muted">{line}</p>}
    </div>
  );
}

export function CompanyCardSkeleton() {
  return <div className="h-[5.5rem] animate-pulse rounded-2xl bg-sunken" aria-hidden />;
}
