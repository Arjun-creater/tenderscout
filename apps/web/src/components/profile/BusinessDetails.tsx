"use client";

// Identity numbers (GSTIN, PAN, Udyam) are shown masked and aren't editable
// here: they're verified facts a bid depends on, so changing them is a
// deliberate admin action, not a form field. Contact details are editable.
import { useState } from "react";
import { Button, Card, CardHeader, Field, inputClass } from "@/components/ui";
import { updateCompany } from "@/lib/api/actions";
import type { CompanyView } from "@/lib/api/types";
import { financialYear, inrShort, mask } from "@/lib/format";
import { useSave } from "./useSave";

const MSME: Record<string, string> = { micro: "Micro", small: "Small", medium: "Medium" };

export function BusinessDetails({ c }: { c: CompanyView }) {
  const [editing, setEditing] = useState(false);
  const facts: Array<[string, string]> = [
    ["Legal name", c.name],
    ["GSTIN", mask(c.gstin)],
    ["PAN", mask(c.pan, 3, 2)],
    ["Udyam number", mask(c.udyam_no, 8, 3)],
    ["MSME category", c.msme_category ? MSME[c.msme_category] : "—"],
    ["Registered in", c.state ?? "—"],
    ["Founded", c.founded_year ? String(c.founded_year) : "—"],
    ["Net worth", inrShort(c.net_worth) ?? "—"],
  ];
  const avg = inrShort(c.average_turnover_last_3_fy);

  return (
    <Card>
      <CardHeader
        title="Business details"
        action={
          !editing && (
            <Button variant="ghost" onClick={() => setEditing(true)}>
              Edit contact
            </Button>
          )
        }
      />
      <div className="grid gap-8 px-7 pb-7 lg:grid-cols-[minmax(0,1fr)_15rem]">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-4">
          {facts.map(([k, v], i) => (
            // The legal name gets a full row: it's the one long value here.
            <div key={k} className={i === 0 ? "col-span-2" : undefined}>
              <dt className="text-sm text-muted">{k}</dt>
              <dd className="mt-0.5 font-medium tabular-nums">{v}</dd>
            </div>
          ))}
        </dl>
        <div>
          <p className="text-sm font-semibold text-muted">Turnover by financial year</p>
          {c.annual_turnover.length === 0 ? (
            <p className="mt-2 text-muted">Not added yet.</p>
          ) : (
            <table className="mt-2 w-full">
              <tbody>
                {c.annual_turnover.map((t) => (
                  <tr key={t.financial_year} className="border-b border-line last:border-b-0">
                    <td className="py-2 text-muted">{financialYear(t.financial_year)}</td>
                    <td className="py-2 text-right font-medium tabular-nums">{inrShort(t.turnover)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {avg && (
            <p className="mt-3 text-sm text-muted">
              3-year average <span className="font-semibold text-ink">{avg}</span>: what tenders check
              against.
            </p>
          )}
        </div>
      </div>
      <div className="border-t border-line px-7 py-5">
        {editing ? (
          <ContactForm c={c} onDone={() => setEditing(false)} />
        ) : (
          <p className="text-muted">
            Contact: <span className="text-ink">{c.contact_name ?? "not set"}</span>
            {" · "}Digest email: <span className="text-ink">{c.notify_email ?? "not set"}</span>
          </p>
        )}
      </div>
    </Card>
  );
}

function ContactForm({ c, onDone }: { c: CompanyView; onDone: () => void }) {
  const { saving, error, setError, save } = useSave();
  const [name, setName] = useState(c.contact_name ?? "");
  const [email, setEmail] = useState(c.notify_email ?? "");
  const [founded, setFounded] = useState(c.founded_year ? String(c.founded_year) : "");

  return (
    <form
      className="grid gap-4 md:grid-cols-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const year = founded.trim() ? Number(founded) : null;
        if (year !== null && (!Number.isInteger(year) || year < 1800 || year > new Date().getFullYear())) {
          setError("Founded: enter a year like 2011.");
          return;
        }
        const ok = await save(() =>
          updateCompany(c.id, {
            contact_name: name.trim() || null,
            notify_email: email.trim() || null,
            founded_year: year,
          }),
        );
        if (ok) onDone();
      }}
    >
      <Field label="Contact person">
        <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)} maxLength={255} />
      </Field>
      <Field label="Digest email" hint="The daily matches go here.">
        <input className={inputClass} type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      </Field>
      <Field label="Founded">
        <input className={inputClass} inputMode="numeric" value={founded} onChange={(e) => setFounded(e.target.value)} />
      </Field>
      <div className="flex items-center gap-3 md:col-span-3">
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
