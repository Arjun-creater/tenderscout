"use client";

// Past projects are what the experience checker matches against "N similar
// works of ₹X in the last Y years": client type (government or not), value,
// completion date, and whether a completion certificate is on file all count.
import { useState } from "react";
import { Button, Card, CardHeader, Chip, Field, inputClass, Table, Td, THead, Th, Tr } from "@/components/ui";
import { addProject, type ProjectInput } from "@/lib/api/actions";
import type { ProjectView } from "@/lib/api/types";
import { inrShort, monthYear } from "@/lib/format";
import { fromLakh } from "@/lib/profile";
import { useSave } from "./useSave";

const CLIENT_TYPES: Record<ProjectInput["client_type"], string> = {
  central_govt: "Central government",
  state_govt: "State government",
  psu: "PSU",
  private: "Private",
};

export function Projects({ companyId, projects }: { companyId: string; projects: ProjectView[] }) {
  const [adding, setAdding] = useState(false);
  return (
    <Card>
      <CardHeader
        title="Past projects"
        subtitle="Tenders ask for similar completed work; these are what gets checked."
        divided
        action={
          !adding && (
            <Button variant="secondary" onClick={() => setAdding(true)}>
              Add project
            </Button>
          )
        }
      />
      {projects.length === 0 ? (
        <p className="px-7 py-8 text-muted">No projects yet.</p>
      ) : (
        <Table>
          <THead>
            <Th>Project</Th>
            <Th>Client</Th>
            <Th>Value</Th>
            <Th>Completed</Th>
            <Th>Certificate</Th>
          </THead>
          <tbody>
            {projects.map((p) => (
              <Tr key={p.id}>
                <Td className="min-w-64 font-semibold">{p.title}</Td>
                <Td>
                  {p.client_name}
                  <p className="text-sm text-muted">{CLIENT_TYPES[p.client_type]}</p>
                </Td>
                <Td className="whitespace-nowrap">{inrShort(p.value)}</Td>
                <Td className="whitespace-nowrap">{p.end_date ? monthYear(p.end_date) : "Ongoing"}</Td>
                <Td>
                  {p.certificate_on_file ? (
                    <Chip tone="good">On file</Chip>
                  ) : (
                    <Chip tone="warn" className="cursor-help">
                      <span title="Tenders usually want a completion certificate as proof">Missing</span>
                    </Chip>
                  )}
                </Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      )}
      {adding && <ProjectForm companyId={companyId} onDone={() => setAdding(false)} />}
    </Card>
  );
}

function ProjectForm({ companyId, onDone }: { companyId: string; onDone: () => void }) {
  const { saving, error, setError, save } = useSave();
  const [f, setF] = useState({
    title: "",
    client_name: "",
    client_type: "state_govt" as ProjectInput["client_type"],
    valueLakh: "",
    start_date: "",
    end_date: "",
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.value });

  return (
    <form
      className="grid gap-4 border-t border-line px-7 py-6 md:grid-cols-2"
      onSubmit={async (e) => {
        e.preventDefault();
        let value: number | null;
        try {
          value = fromLakh(f.valueLakh, "Value");
        } catch (err) {
          return setError((err as Error).message);
        }
        if (!f.title.trim() || !f.client_name.trim() || value === null) {
          return setError("Title, client and value are needed.");
        }
        if (f.start_date && f.end_date && f.end_date < f.start_date) {
          return setError("The end date is before the start date.");
        }
        const ok = await save(() =>
          addProject(companyId, {
            title: f.title.trim(),
            client_name: f.client_name.trim(),
            client_type: f.client_type,
            value,
            start_date: f.start_date || null,
            end_date: f.end_date || null,
          }),
        );
        if (ok) onDone();
      }}
    >
      <Field label="Project" className="md:col-span-2">
        <input className={inputClass} value={f.title} onChange={set("title")} maxLength={500} placeholder="CCTV at 12 bus depots" />
      </Field>
      <Field label="Client">
        <input className={inputClass} value={f.client_name} onChange={set("client_name")} maxLength={255} />
      </Field>
      <Field label="Client type">
        <select className={inputClass} value={f.client_type} onChange={set("client_type")}>
          {Object.entries(CLIENT_TYPES).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Value (₹ lakh)">
        <input className={inputClass} inputMode="decimal" value={f.valueLakh} onChange={set("valueLakh")} />
      </Field>
      <div className="grid grid-cols-2 gap-4">
        <Field label="Started">
          <input className={inputClass} type="date" value={f.start_date} onChange={set("start_date")} />
        </Field>
        <Field label="Completed" hint="Blank if ongoing">
          <input className={inputClass} type="date" value={f.end_date} onChange={set("end_date")} />
        </Field>
      </div>
      <div className="flex items-center gap-3 md:col-span-2">
        <Button type="submit" disabled={saving}>
          {saving ? "Saving…" : "Add project"}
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
