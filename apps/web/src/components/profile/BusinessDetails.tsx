"use client";

// The facts eligibility is checked against: identity numbers, MSME category,
// turnover, net worth. The person declares them here (there is no admin to
// do it for a self-service signup); the checkers still ask for the documents
// that prove them, and every change is kept in the audit log.
// Identity numbers are masked unless the form is open.
import { Plus, X } from "lucide-react";
import { useState } from "react";
import { Button, Card, CardHeader, Field, inputClass } from "@/components/ui";
import { updateCompany } from "@/lib/api/actions";
import type { CompanyView } from "@/lib/api/types";
import { financialYear, inrShort, mask } from "@/lib/format";
import { lastCompleteFinancialYear, STATES, fyLabel } from "@/lib/india";
import { type BusinessForm, businessForm, businessPatch } from "@/lib/profile";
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

  if (editing) {
    return (
      <Card>
        <CardHeader
          title="Business details"
          subtitle="What you declare here is checked against each tender. Keep the documents that prove it in Documents below."
        />
        <BusinessDetailsForm c={c} onDone={() => setEditing(false)} />
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader
        title="Business details"
        action={
          <Button variant="ghost" onClick={() => setEditing(true)}>
            Edit details
          </Button>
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
        <p className="text-muted">
          Contact: <span className="text-ink">{c.contact_name ?? "not set"}</span>
          {c.digest.available.includes("email") && (
            <>
              {" · "}Digest email: <span className="text-ink">{c.notify_email ?? "not set"}</span>
            </>
          )}
        </p>
      </div>
    </Card>
  );
}

/** The next year to suggest: older than every row, or the last complete FY. */
function nextYear(rows: BusinessForm["turnover"]): string {
  const starts = rows.map((r) => Number(r.financial_year.slice(0, 4))).filter(Number.isFinite);
  return starts.length ? fyLabel(Math.min(...starts) - 1) : lastCompleteFinancialYear(new Date());
}

function BusinessDetailsForm({ c, onDone }: { c: CompanyView; onDone: () => void }) {
  const { saving, error, setError, save } = useSave();
  const [initial] = useState(() => businessForm(c));
  const [form, setForm] = useState(initial);
  const set = <K extends keyof BusinessForm>(key: K, value: BusinessForm[K]) => setForm((f) => ({ ...f, [key]: value }));
  const setRow = (i: number, key: "financial_year" | "lakh", value: string) =>
    set(
      "turnover",
      form.turnover.map((r, j) => (j === i ? { ...r, [key]: value } : r)),
    );

  return (
    <form
      className="space-y-6 px-7 pb-7"
      onSubmit={async (e) => {
        e.preventDefault();
        let patch;
        try {
          patch = businessPatch(initial, form, new Date().getFullYear());
        } catch (err) {
          setError((err as Error).message);
          return;
        }
        if (Object.keys(patch).length === 0) return onDone();
        if (await save(() => updateCompany(c.id, patch))) onDone();
      }}
    >
      <div className="grid gap-4 md:grid-cols-3">
        <Field label="GSTIN">
          <input
            className={`${inputClass} uppercase`}
            value={form.gstin}
            onChange={(e) => set("gstin", e.target.value)}
            maxLength={15}
            placeholder="07ABCDE1234F1Z5"
            autoComplete="off"
          />
        </Field>
        <Field label="PAN" hint="Characters 3 to 12 of the GSTIN.">
          <input
            className={`${inputClass} uppercase`}
            value={form.pan}
            onChange={(e) => set("pan", e.target.value)}
            maxLength={10}
            placeholder="ABCDE1234F"
            autoComplete="off"
          />
        </Field>
        <Field label="Udyam number" hint="For MSE exemptions (EMD, relaxed criteria).">
          <input
            className={`${inputClass} uppercase`}
            value={form.udyam_no}
            onChange={(e) => set("udyam_no", e.target.value)}
            maxLength={19}
            placeholder="UDYAM-DL-07-0012345"
            autoComplete="off"
          />
        </Field>
        <Field label="MSME category">
          <select className={inputClass} value={form.msme_category} onChange={(e) => set("msme_category", e.target.value)}>
            <option value="">Not registered</option>
            <option value="micro">Micro</option>
            <option value="small">Small</option>
            <option value="medium">Medium</option>
          </select>
        </Field>
        <Field label="Registered in">
          <select className={inputClass} value={form.state} onChange={(e) => set("state", e.target.value)}>
            <option value="">Choose a state</option>
            {STATES.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </Field>
        <Field label="Founded">
          <input
            className={inputClass}
            inputMode="numeric"
            value={form.founded_year}
            onChange={(e) => set("founded_year", e.target.value)}
            placeholder="2011"
          />
        </Field>
        <Field label="Net worth (₹ lakh)" hint="From your latest audited balance sheet.">
          <input
            className={inputClass}
            inputMode="decimal"
            value={form.net_worth_lakh}
            onChange={(e) => set("net_worth_lakh", e.target.value)}
            placeholder="45"
          />
        </Field>
        <Field label="Contact person">
          <input
            className={inputClass}
            value={form.contact_name}
            onChange={(e) => set("contact_name", e.target.value)}
            maxLength={255}
          />
        </Field>
        {c.digest.available.includes("email") && (
          <Field label="Digest email" hint="The daily matches go here.">
            <input
              className={inputClass}
              type="email"
              value={form.notify_email}
              onChange={(e) => set("notify_email", e.target.value)}
            />
          </Field>
        )}
      </div>

      <fieldset>
        <legend className="text-sm font-semibold text-muted">Turnover by financial year (₹ lakh)</legend>
        <p className="mt-1 text-sm text-subtle">
          Tenders usually check the average of the last three years. Use your CA-certified figures.
        </p>
        <div className="mt-3 space-y-2">
          {form.turnover.map((row, i) => (
            <div key={i} className="flex items-center gap-3">
              <input
                aria-label={`Financial year, row ${i + 1}`}
                className={`${inputClass} w-32`}
                value={row.financial_year}
                onChange={(e) => setRow(i, "financial_year", e.target.value)}
                placeholder="2024-25"
              />
              <input
                aria-label={`Turnover in lakh, ${row.financial_year || `row ${i + 1}`}`}
                className={`${inputClass} w-40`}
                inputMode="decimal"
                value={row.lakh}
                onChange={(e) => setRow(i, "lakh", e.target.value)}
                placeholder="61"
              />
              <Button
                variant="secondary"
                className="!px-3"
                aria-label={`Remove ${row.financial_year || `row ${i + 1}`}`}
                onClick={() => set("turnover", form.turnover.filter((_, j) => j !== i))}
              >
                <X className="size-4" aria-hidden />
              </Button>
            </div>
          ))}
        </div>
        <Button
          variant="secondary"
          className="mt-3"
          onClick={() => set("turnover", [...form.turnover, { financial_year: nextYear(form.turnover), lakh: "" }])}
          disabled={form.turnover.length >= 10}
        >
          <Plus className="size-4" aria-hidden />
          Add a year
        </Button>
      </fieldset>

      <div className="flex items-center gap-3">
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
