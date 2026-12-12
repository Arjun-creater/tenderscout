import { Card } from "@/components/ui";

/** What a page shows before any company profile exists. */
export function NoCompany() {
  return (
    <Card className="max-w-xl px-8 py-7">
      <h2 className="text-2xl font-bold">No company profile yet</h2>
      <p className="mt-3 text-muted">
        Run <code>make seed</code> to create the demo company, then reload this page.
      </p>
    </Card>
  );
}
