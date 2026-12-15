"use client";

// "What to look for": what the daily matching agent filters and ranks on.
// Sectors and keywords feed the embedding match and the LLM rerank; states
// and the value range are hard filters in the SQL step, before any LLM call.
import { useState } from "react";
import { Button, Card, CardHeader, Field, inputClass, Tag } from "@/components/ui";
import { updateCompany } from "@/lib/api/actions";
import type { CompanyView } from "@/lib/api/types";
import { inrShort } from "@/lib/format";
import { preferencesPatch, toLakh } from "@/lib/profile";
import { useSave } from "./useSave";

export function Preferences({ c }: { c: CompanyView }) {
  const [editing, setEditing] = useState(false);
  return (
    <Card>
      <CardHeader
        title="What to look for"
        subtitle="The matching agent uses these every day."
        action={
          !editing && (
            <Button variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
          )
        }
      />
      <div className="px-7 pb-7">{editing ? <PreferencesForm c={c} onDone={() => setEditing(false)} /> : <View c={c} />}</div>
    </Card>
  );
}

function View({ c }: { c: CompanyView }) {
  const min = inrShort(c.min_tender_value);
  const max = inrShort(c.max_tender_value);
  const derived = inrShort(c.effective_max_tender_value);
  const channels = c.digest.channels.map((ch) => (ch === "email" ? "email" : "Telegram")).join(" and ");
  return (
    <dl className="space-y-5">
      <Row label="Sectors">
        <Tags items={c.sectors} tone="accent" />
      </Row>
      <Row label="Keywords">
        <Tags items={c.keywords} tone="plain" />
      </Row>
      <Row label="States you work in">
        <Tags items={c.operating_states} tone="plain" />
      </Row>
      <Row label="Tender value">
        {min || max ? `${min ?? "Any"} to ${max ?? "any"}` : "Any"}
        {!max && derived && (
          <span className="block text-sm text-muted">
            Above {derived} is skipped for now: {c.matching.max_value_multiple}× your average turnover, a usual
            eligibility limit.
          </span>
        )}
      </Row>
      {/* Only where the site can send one (a mail server or a Telegram bot). */}
      {c.digest.available.length > 0 && (
        <Row label="Daily digest">
          {channels ? `${c.digest.time}, by ${channels}` : "Off: add an email above"}
          <span className="block text-sm text-muted">
            Tenders scoring {c.matching.min_score}% or more, closing in {c.matching.min_days_to_deadline}+ days.
          </span>
        </Row>
      )}
    </dl>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[10rem_minmax(0,1fr)]">
      <dt className="text-muted">{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Tags({ items, tone }: { items: string[]; tone: "accent" | "plain" }) {
  if (items.length === 0) return <span className="text-muted">None yet</span>;
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((t) => (
        <Tag key={t} tone={tone}>
          {t}
        </Tag>
      ))}
    </div>
  );
}

function PreferencesForm({ c, onDone }: { c: CompanyView; onDone: () => void }) {
  const { saving, error, setError, save } = useSave();
  const [form, setForm] = useState({
    sectors: c.sectors.join(", "),
    keywords: c.keywords.join(", "),
    states: c.operating_states.join(", "),
    minLakh: toLakh(c.min_tender_value),
    maxLakh: toLakh(c.max_tender_value),
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setForm({ ...form, [k]: e.target.value });

  return (
    <form
      className="grid gap-4 md:grid-cols-2"
      onSubmit={async (e) => {
        e.preventDefault();
        let patch;
        try {
          patch = preferencesPatch(form, c);
        } catch (err) {
          setError((err as Error).message);
          return;
        }
        if (Object.keys(patch).length === 0) return onDone();
        if (await save(() => updateCompany(c.id, patch))) onDone();
      }}
    >
      <Field label="Sectors" hint="Comma-separated, e.g. CCTV and surveillance, access control" className="md:col-span-2">
        <input className={inputClass} value={form.sectors} onChange={set("sectors")} />
      </Field>
      <Field label="Keywords" hint="Words tenders you want tend to use" className="md:col-span-2">
        <textarea className={inputClass} rows={2} value={form.keywords} onChange={set("keywords")} />
      </Field>
      <Field label="States you work in" className="md:col-span-2">
        <input className={inputClass} value={form.states} onChange={set("states")} />
      </Field>
      <Field label="Smallest tender (₹ lakh)" hint="Blank: no minimum">
        <input className={inputClass} inputMode="decimal" value={form.minLakh} onChange={set("minLakh")} />
      </Field>
      <Field label="Largest tender (₹ lakh)" hint={`Blank: ${c.matching.max_value_multiple}× your average turnover`}>
        <input className={inputClass} inputMode="decimal" value={form.maxLakh} onChange={set("maxLakh")} />
      </Field>
      <div className="flex items-center gap-3 md:col-span-2">
        <Button type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </Button>
        <Button variant="secondary" onClick={onDone} disabled={saving}>
          Cancel
        </Button>
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}
          </p>
        )}
      </div>
    </form>
  );
}
