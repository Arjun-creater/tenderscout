import Link from "next/link";
import type { ReactNode } from "react";
import { ButtonLink, Card, Chip, SeverityBadge } from "@/components/ui";
import { checkLook, type CheckStatus, type Severity } from "@/lib/status";

export const SUPPORT_EMAIL = "support@tenderscout.in";

/** The sections the top bar links to; a test checks each id exists. */
export const SECTIONS = [
  { id: "how-it-works", label: "How it works" },
  { id: "reading-results", label: "Reading results" },
  { id: "faq", label: "FAQ" },
] as const;

const PROBLEMS = [
  {
    title: "Too many websites",
    text: "Tenders are spread across central, state, railway, defence and PSU portals. No small team can check them all every day.",
  },
  {
    title: "Too long to read",
    text: "A single tender can run past 100 pages. The rules that decide whether you qualify are buried inside.",
  },
  {
    title: "Hidden traps",
    text: "Heavy delay penalties, long-held guarantees and slow payment terms are easy to miss until it is too late.",
  },
];

const STEPS: Array<{ title: string; text: ReactNode }> = [
  {
    title: "Set up your company profile, once",
    text: (
      <>
        Add your turnover for the last three years, the services you offer, the states you work in, and your
        past projects. Upload certificates such as GST, Udyam (MSME), ISO and audited balance sheets. The more
        complete your profile, the more accurate your results. <InlineLink href="/profile">Open your profile</InlineLink>
      </>
    ),
  },
  {
    title: "Get your daily matches",
    text: (
      <>
        Every morning TenderScout checks new tenders and shows the ones that fit your business on your
        dashboard, with a match score. You also get a short digest by email or Telegram. Found a tender
        somewhere else? Use <strong>Upload tender PDF</strong>. <InlineLink href="/">Open your dashboard</InlineLink>
      </>
    ),
  },
  {
    title: "Open a tender to see the full analysis",
    text: (
      <>
        TenderScout lists every eligibility rule, checks each one against your profile, flags risky clauses and
        gives a recommendation. Click any page reference to see the exact text in the tender.{" "}
        <InlineLink href="/bids">See your analyses</InlineLink>
      </>
    ),
  },
  {
    title: "Ask questions, then decide",
    text: (
      <>
        Not sure about something? Type it into <strong>Ask this tender</strong>, for example &ldquo;What is the
        warranty period?&rdquo;. When you&rsquo;re ready, choose <strong>Bid</strong> or <strong>No bid</strong>.
        Nothing happens until you decide.
      </>
    ),
  },
  {
    title: "Prepare your bid",
    text: "If you choose Bid, TenderScout prepares a compliance checklist and first drafts of the documents. Review them, collect anything marked missing, and submit your bid yourself on the official portal.",
  },
];

// Labels and colours come from lib/status, so they match the analysis screen.
const STATUSES: Array<[CheckStatus, string]> = [
  ["met", "Your profile meets this rule."],
  ["not_met", "You don't meet this rule. Usually a reason not to bid."],
  ["missing_doc", "You may qualify, but the proof isn't in your profile yet. Upload it."],
  ["unclear", "The tender's wording is ambiguous. Read the cited page or ask at the pre-bid meeting."],
];

const RISKS: Array<[Severity, string]> = [
  ["high", "Could cost you heavily, such as large delay penalties. Read before deciding."],
  ["medium", "Affects cash flow or effort, such as long-held guarantees or slow payment."],
  ["low", "Worth knowing, such as service-level targets."],
];

const DOES = [
  "Finds tenders that match your business",
  "Checks each eligibility rule against your profile",
  "Flags risky clauses and missing documents",
  "Answers questions from the tender's own text, with page numbers",
  "Prepares checklists and first drafts when you decide to bid",
];

const DOES_NOT = [
  "It never submits a bid for you",
  "It never decides to bid on your behalf",
  "It doesn't set your price",
  "It doesn't replace legal or financial advice",
  "Always confirm key details in the original tender before you submit",
];

const FAQ: Array<{ q: string; a: ReactNode }> = [
  {
    q: "Which tender websites do you cover?",
    a: "Today: GeM. New listings arrive every day and their PDFs download automatically. For CPPP and state portals, download the tender PDF there (they ask for a CAPTCHA) and upload it with Attach PDF. More portals are being added.",
  },
  {
    q: "How accurate are the results?",
    a: "Every result points to the page it came from, so you can verify it quickly. On scanned pages the quote is checked against the OCR text and the match is shown as a percentage. AI can still misread a document, so check the cited page for anything important.",
  },
  {
    q: "Who can see my company documents?",
    a: "Only your account. Your documents are used only to check tenders for your company and are never shown to other users.",
  },
  {
    q: "What if a tender is changed after it's published?",
    a: "If a corrigendum (correction) is attached to the tender, the analysis uses the corrected terms, such as a new deadline or turnover limit, and shows which rule changed.",
  },
  {
    q: "Why don't I see any matches?",
    a: "Check that your profile lists your services and states, and that your tender value range isn't too narrow. New matches arrive every morning.",
  },
  {
    q: "Why does a tender say Attach PDF?",
    a: "TenderScout couldn't download its document: the portal needs a CAPTCHA or login, or the download failed. Download the PDF from the portal yourself and attach it; the analysis starts straight away.",
  },
];

/** What TenderScout is and how to use it. Static: no API calls. */
export function About() {
  return (
    <div className="mx-auto max-w-5xl space-y-20">
      <div className="space-y-6">
        <nav aria-label="About sections" className="flex flex-wrap gap-2">
          {SECTIONS.map((s) => (
            <a
              key={s.id}
              href={`#${s.id}`}
              className="rounded-full border border-line bg-surface px-4 py-1.5 text-muted hover:text-ink"
            >
              {s.label}
            </a>
          ))}
        </nav>
        <section>
          <p className="text-sm font-semibold uppercase tracking-wider text-accent">About TenderScout</p>
          <h1 className="mt-4 max-w-3xl font-display text-5xl font-bold leading-tight md:text-6xl">
            Win more government tenders without reading every page yourself
          </h1>
          <p className="mt-6 max-w-3xl text-xl leading-relaxed text-muted">
            TenderScout finds government tenders that fit your business, reads the tender documents for you, checks
            whether you qualify, and warns you about risky clauses. Every answer shows the page it came from, so you
            can check it in seconds.
          </p>
          <p className="mt-6 font-semibold">TenderScout recommends. You always make the final decision.</p>
        </section>
      </div>

      <Section title="Why we built it">
        <div className="grid gap-4 md:grid-cols-3">
          {PROBLEMS.map((p) => (
            <Card key={p.title} className="p-6">
              <h3 className="text-lg font-bold">{p.title}</h3>
              <p className="mt-2 text-muted">{p.text}</p>
            </Card>
          ))}
        </div>
      </Section>

      <Section id="how-it-works" title="How to use TenderScout">
        <ol className="space-y-3">
          {STEPS.map((s, i) => (
            <li key={s.title}>
              <Card className="flex gap-5 p-6">
                <span
                  className="grid size-9 shrink-0 place-items-center rounded-full bg-ink font-semibold text-white"
                  aria-hidden
                >
                  {i + 1}
                </span>
                <div>
                  <h3 className="text-lg font-bold">{s.title}</h3>
                  <p className="mt-1 leading-relaxed text-muted">{s.text}</p>
                </div>
              </Card>
            </li>
          ))}
        </ol>
      </Section>

      <Section id="reading-results" title="Reading your results">
        <div className="grid gap-4 md:grid-cols-2">
          <Card className="p-6">
            <h3 className="text-lg font-bold">Eligibility status</h3>
            <dl className="mt-4 space-y-4">
              {STATUSES.map(([status, text]) => {
                const look = checkLook(status);
                return (
                  <div key={status} className="grid grid-cols-[10rem_1fr] items-start gap-4">
                    <dt>
                      <Chip tone={look.tone}>{look.label}</Chip>
                    </dt>
                    <dd className="text-muted">{text}</dd>
                  </div>
                );
              })}
            </dl>
            <div className="mt-5 space-y-2 border-t border-line pt-4 text-sm text-muted">
              <p>
                <strong className="text-ink">Waived for MSEs:</strong> the rule doesn&rsquo;t apply to you because
                you hold a valid Udyam certificate in the category the tender exempts.
              </p>
              <p>
                <strong className="text-ink">Other options not needed:</strong> when a tender accepts one of
                several options (for example three projects of 40% or one of 80%), only the best one is shown.
              </p>
            </div>
          </Card>
          <Card className="p-6">
            <h3 className="text-lg font-bold">Risk flags</h3>
            <dl className="mt-4 space-y-4">
              {RISKS.map(([severity, text]) => (
                <div key={severity} className="flex items-start gap-4">
                  <dt>
                    <SeverityBadge severity={severity} />
                  </dt>
                  <dd className="text-muted">{text}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-5 border-t border-line pt-4 text-sm text-muted">
              The score shows how many rules you meet. It is not a chance of winning: price and competition still
              decide who gets the contract.
            </p>
          </Card>
        </div>
      </Section>

      <div className="grid gap-4 md:grid-cols-2">
        <ListCard title="What TenderScout does" items={DOES} />
        <ListCard title="What it does not do" items={DOES_NOT} />
      </div>

      <section className="rounded-2xl border border-accent/20 bg-accent-soft p-7 text-accent">
        <h2 className="text-2xl font-bold">Registered as a micro or small enterprise?</h2>
        <p className="mt-3 max-w-3xl leading-relaxed">
          Add your Udyam number to your profile. Under the government&rsquo;s procurement policy for micro and small
          enterprises, you may be exempt from the earnest money deposit (EMD) and eligible for relaxed turnover or
          experience rules. TenderScout points these out in each analysis. Check the exact terms in each tender.
        </p>
      </section>

      <Section id="faq" title="Frequently asked questions">
        <div className="grid gap-4 md:grid-cols-2">
          {FAQ.map((f) => (
            <Card key={f.q} className="p-6">
              <h3 className="font-bold">{f.q}</h3>
              <p className="mt-2 leading-relaxed text-muted">{f.a}</p>
            </Card>
          ))}
        </div>
      </Section>

      <Card tone="dark" className="flex flex-wrap items-center justify-between gap-6 p-8">
        <div>
          <h2 className="text-2xl font-bold">Need help?</h2>
          <p className="mt-1 text-white/70">
            Write to us at{" "}
            <a href={`mailto:${SUPPORT_EMAIL}`} className="text-white underline underline-offset-4">
              {SUPPORT_EMAIL}
            </a>
            .
          </p>
        </div>
        <ButtonLink href="/profile" variant="inverse">
          Set up your profile
        </ButtonLink>
      </Card>
    </div>
  );
}

function Section({ id, title, children }: { id?: string; title: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className="scroll-mt-24">
      <h2 id={id ? `${id}-title` : undefined} className="mb-6 font-display text-3xl font-bold">
        {title}
      </h2>
      {children}
    </section>
  );
}

function ListCard({ title, items }: { title: string; items: string[] }) {
  return (
    <Card className="p-6">
      <h2 className="text-xl font-bold">{title}</h2>
      <ul className="mt-4 list-disc space-y-1.5 pl-5 text-muted">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </Card>
  );
}

function InlineLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} className="text-accent underline underline-offset-4 hover:text-accent-hover">
      {children}
    </Link>
  );
}
