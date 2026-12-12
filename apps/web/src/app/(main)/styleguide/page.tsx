import {
  Button,
  Card,
  CardHeader,
  Chip,
  FilterPill,
  ScoreRing,
  SeverityBadge,
  StatCard,
  Table,
  Tag,
  Td,
  THead,
  Th,
  Tr,
} from "@/components/ui";
import { daysLeftLabel, inrShort, mask } from "@/lib/format";
import { checkLook, documentLook, eligibilityTone, type Tone } from "@/lib/status";

export const metadata = { title: "Styleguide" };

/** Every shared component with sample data, for reviewing the design system. */
export default function StyleguidePage() {
  const tones: Tone[] = ["good", "warn", "bad", "neutral", "accent"];
  return (
    <div className="space-y-10">
      <header>
        <p className="text-muted">Design system</p>
        <h1 className="text-5xl font-bold">Styleguide</h1>
      </header>

      <section className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-4">
        <StatCard label="New matches today" value={7} detail="from 1,284 tenders scanned" />
        <StatCard label="Closing in 7 days" value={3} detail="earliest: 18 Dec" />
        <StatCard label="Bids in progress" value={2} detail={`${inrShort(21_000_000)} total value`} />
        <StatCard label="Documents expiring" value={1} detail="ISO 9001 · expires 14 Jan" tone="warn" />
      </section>

      <Card>
        <CardHeader title="Chips" />
        <div className="flex flex-wrap gap-3 px-7 pb-7">
          {(["met", "not_met", "missing_doc", "unclear"] as const).map((s) => {
            const l = checkLook(s);
            return (
              <Chip key={s} tone={l.tone}>
                {l.label}
              </Chip>
            );
          })}
          <Chip tone={eligibilityTone("eligible")}>Eligible · 2 risks</Chip>
          <Chip tone={eligibilityTone("not_eligible")}>Not eligible · turnover</Chip>
          <Chip tone={documentLook("expiring", 35).tone}>{documentLook("expiring", 35).label}</Chip>
          {tones.map((t) => (
            <Chip key={t} tone={t}>
              {t}
            </Chip>
          ))}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Matched tenders"
          divided
          action={
            <div className="flex gap-3">
              <FilterPill href="/styleguide" active>
                All 7
              </FilterPill>
              <FilterPill href="/styleguide?f=eligible" active={false}>
                Eligible
              </FilterPill>
            </div>
          }
        />
        <Table>
          <THead>
            <Th>Tender</Th>
            <Th>Value</Th>
            <Th>Closes</Th>
            <Th>Match</Th>
            <Th>Eligibility</Th>
          </THead>
          <tbody>
            <Tr>
              <Td>
                <p className="font-semibold">Annual maintenance of CCTV at 40 metro stations</p>
                <p className="mt-1 text-muted">Pune Metro Rail · CPPP · Pune, MH</p>
              </Td>
              <Td>{inrShort(6_400_000)}</Td>
              <Td>
                21 Dec<p className="text-bad">{daysLeftLabel(11)}</p>
              </Td>
              <Td className="font-semibold">86%</Td>
              <Td>
                <Chip tone="warn">1 document missing</Chip>
              </Td>
            </Tr>
          </tbody>
        </Table>
      </Card>

      <section className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title="Risk flags" />
          <ul className="space-y-4 px-7 pb-7">
            {(["high", "medium", "low"] as const).map((s) => (
              <li key={s} className="flex gap-4">
                <SeverityBadge severity={s} />
                <span>
                  Penalty of 0.5% of contract value per day of delay.{" "}
                  <a className="text-accent underline underline-offset-4" href="#">
                    p. 41
                  </a>
                </span>
              </li>
            ))}
          </ul>
        </Card>
        <Card>
          <CardHeader title="Buttons, tags, formatting" />
          <div className="space-y-5 px-7 pb-7">
            <div className="flex flex-wrap gap-3">
              <Button>Upload tender PDF</Button>
              <Button variant="secondary">Add project</Button>
              <Button variant="ghost">Replace</Button>
            </div>
            <div className="flex flex-wrap gap-2">
              <Tag>CCTV and surveillance</Tag>
              <Tag tone="plain">Maharashtra</Tag>
            </div>
            <p className="text-muted">
              {inrShort(128_000)} · {inrShort(6_400_000)} · {inrShort(18_000_000)} ·{" "}
              {inrShort(30_000_000)} · {mask("27AABCS1234F1Z5")}
            </p>
          </div>
        </Card>
      </section>

      <Card tone="dark" className="flex flex-wrap items-center gap-8 p-9">
        <ScoreRing score={86} />
        <div className="min-w-64 flex-1">
          <p className="text-sm tracking-widest text-white/70 uppercase">Agent recommendation</p>
          <h2 className="mt-2 text-3xl font-bold">Bid, after you get one missing document</h2>
        </div>
        <div className="flex w-full max-w-md flex-col gap-3">
          <Button variant="inverse">Bid: draft documents</Button>
          <div className="grid grid-cols-2 gap-3">
            <Button variant="inverse-outline">No bid</Button>
            <Button variant="inverse-outline">Ask a question</Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
