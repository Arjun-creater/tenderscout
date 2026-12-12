import { TopBar } from "@/components/shell/TopBar";

export default function AnalysisPage() {
  return (
    <>
      <TopBar trail="Tenders / analysis" />
      <main className="mx-auto max-w-[90rem] px-10 py-10">
        <h1 className="text-5xl font-bold">Tender analysis</h1>
        <p className="mt-3 text-muted">Built in step 7d.</p>
      </main>
    </>
  );
}
