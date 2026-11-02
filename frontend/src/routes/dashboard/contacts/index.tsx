import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { toast } from "sonner";
import { PageHeader, PlusDisc, Soon, card, outlineBtn, primaryBtn } from "@/components/op";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ContactsTable } from "./-contacts-table";

export const Route = createFileRoute("/dashboard/contacts/")({
  validateSearch: (search: Record<string, unknown>): { q?: string } => ({
    q: typeof search.q === "string" ? search.q : undefined,
  }),
  component: ContactsPage,
});

const FIELDS = [
  { key: "name", label: "Name", required: true },
  { key: "phone_country_code", label: "Phone country code", required: false },
  { key: "phone_number", label: "Phone number", required: true },
  { key: "instagram_username", label: "Instagram username", required: false },
  { key: "facebook_user_id", label: "Facebook user ID", required: false },
] as const;

const NONE = "__none__"; // Radix Select can't use an empty-string value.

const normalize = (s: string) => s.trim().toLowerCase().replace(/\s+/g, "_");

const ALIASES: Record<string, string[]> = {
  name: ["name"],
  phone_country_code: ["phone_country_code", "country_code", "cc"],
  phone_number: ["phone_number", "phone", "number"],
  instagram_username: ["instagram_username", "instagram", "ig"],
  facebook_user_id: ["facebook_user_id", "facebook", "fb"],
};

class HttpError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(formatError(detail, "Upload failed"));
  }
}

// The file itself is the request body; the API reads it (api/modules/uploads/reader.py).
async function sendFile(path: string, file: Blob, params: Record<string, string>) {
  const res = await fetch(`${API}${path}?${new URLSearchParams(params)}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new HttpError(res.status, data.detail);
  return data;
}

function autoGuess(headers: string[]): Record<string, string> {
  const normalized = new Map(headers.map((h) => [normalize(h), h]));
  const guess: Record<string, string> = {};
  for (const field of FIELDS) {
    for (const alias of ALIASES[field.key]) {
      const match = normalized.get(alias);
      if (match) {
        guess[field.key] = match;
        break;
      }
    }
  }
  return guess;
}

function ContactsPage() {
  const [file, setFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<React.ReactNode>("");
  const [result, setResult] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  const { q } = Route.useSearch();
  const navigate = useNavigate();
  // A ?q= link filters the table once, then leaves the URL so the same link filters it again.
  const [linked, setLinked] = useState<string | undefined>();
  const [filter, setFilter] = useState({ q: "", n: 0 });
  if (q !== linked) {
    setLinked(q);
    if (q !== undefined) setFilter((f) => ({ q, n: f.n + 1 }));
  }
  useEffect(() => {
    if (q !== undefined) void navigate({ to: "/dashboard/contacts", search: {}, replace: true });
  }, [q, navigate]);
  const [panel, setPanel] = useState<"add" | "import" | null>(null);
  const [total, setTotal] = useState<number | null>(null);

  // Unfiltered total for the headline card, independent of the table's search.
  useEffect(() => {
    fetch(`${API}/contacts?limit=1`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setTotal(d.total ?? 0))
      .catch(() => {});
  }, [refreshKey]);

  function reset() {
    setHeaders([]);
    setMapping({});
    setResult("");
    setError("");
  }

  async function onFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const selected = e.target.files?.[0] ?? null;
    setFile(selected);
    reset();
    if (!selected) return;
    if (!/\.(csv|xlsx)$/i.test(selected.name)) {
      setError("Only CSV and Excel (.xlsx) files are allowed");
      return;
    }

    setLoading(true);
    try {
      // A CSV's header row is in its first megabyte; an .xlsx is a zip, so it goes whole.
      const head = /\.csv$/i.test(selected.name) ? selected.slice(0, 1024 * 1024) : selected;
      const { headers: found } = await sendFile("/contacts/uploads/headers", head, { file_name: selected.name });
      setHeaders(found);
      setMapping(autoGuess(found));
    } catch (error) {
      setError(
        error instanceof HttpError
          ? errorMessage(error.status, error.message)
          : "This file could not be read: could not reach the server.",
      );
    } finally {
      setLoading(false);
    }
  }

  const missingRequired = FIELDS.filter(
    (f) => f.required && !mapping[f.key],
  ).map((f) => f.label);

  async function onUpload() {
    if (!file) return;
    setError("");
    setResult("");
    setLoading(true);
    try {
      setResult(`Uploading ${file.name}… Keep this page open until it's sent.`);
      let { upload } = await sendFile("/contacts/uploads", file, {
        file_name: file.name.slice(0, 255),
        mapping: JSON.stringify(mapping),
      });
      while (upload.status === "IMPORTING") {
        setResult(
          `Importing ${file.name} in the background: ${upload.rows_done.toLocaleString()} of ` +
            `${upload.rows_total.toLocaleString()} rows saved. You can leave this page.`,
        );
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const poll = await fetch(`${API}/contacts/uploads/${upload.id}`, { credentials: "include" });
        if (poll.ok) upload = (await poll.json()).upload;
      }
      if (upload.status === "FAILED") {
        setResult("");
        // rows_total is only set once the whole file arrived.
        setError(
          upload.rows_total == null
            ? "The upload stopped before the end of the file; upload it again"
            : "No valid contacts found in file",
        );
        return;
      }
      setResult(
        `${upload.file_name}: ${upload.rows_done} rows, ${upload.contacts} contacts imported.`,
      );
      setRefreshKey((k) => k + 1); // reload the table below
    } catch (error) {
      setResult("");
      setError(
        error instanceof HttpError
          ? errorMessage(error.status, error.message)
          : "The upload stopped before the whole file was sent: could not reach the server. Upload the file again.",
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader title="Contacts" subtitle="Everyone who has said hello, in one place.">
        <button type="button" className={primaryBtn} onClick={() => setPanel(panel === "add" ? null : "add")} aria-expanded={panel === "add"}>
          <PlusDisc />
          Add contact
        </button>
        <button type="button" className={outlineBtn} onClick={() => setPanel(panel === "import" ? null : "import")} aria-expanded={panel === "import"}>
          Import CSV
        </button>
      </PageHeader>

      {panel === "add" && <AddContact onAdded={() => setRefreshKey((k) => k + 1)} onClose={() => setPanel(null)} />}

      {panel === "import" && (
        <section aria-label="Import contacts" className={`${card} flex flex-col gap-5 p-5`}>
          <div>
            <h2 className="m-0 text-[17px] font-semibold">Import contacts</h2>
            <p className="m-0 mt-1 text-[13px] text-[var(--op-muted)]">Upload a CSV or Excel file, then map its columns to our contact fields.</p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="file">File (.csv, .xlsx)</Label>
            <input
              id="file"
              type="file"
              accept=".csv,.xlsx"
              onChange={onFileChange}
              className="text-sm file:mr-4 file:cursor-pointer file:rounded-full file:border-[1.5px] file:border-[var(--op-rust)] file:bg-transparent file:px-4 file:py-1.5 file:text-sm file:font-semibold file:text-[var(--op-rust)]"
            />
          </div>

          {headers.length > 0 && (
            <div className="flex flex-col gap-4">
              <p className="m-0 text-sm font-medium">Map columns</p>
              {FIELDS.map((field) => (
                <div key={field.key} className="grid grid-cols-1 items-center gap-2 sm:grid-cols-[220px_1fr]">
                  <Label htmlFor={field.key}>
                    {field.label}
                    {field.required && <span className="text-destructive"> *</span>}
                  </Label>
                  <Select
                    value={mapping[field.key] ?? NONE}
                    onValueChange={(value) =>
                      setMapping((prev) => {
                        const next = { ...prev };
                        if (value === NONE) delete next[field.key];
                        else next[field.key] = value;
                        return next;
                      })
                    }
                  >
                    <SelectTrigger id={field.key} className="w-full">
                      <SelectValue placeholder="Select a column" />
                    </SelectTrigger>
                    <SelectContent>
                      {!field.required && <SelectItem value={NONE}>— none —</SelectItem>}
                      {headers.map((header) => (
                        <SelectItem key={header} value={header}>
                          {header}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              ))}

              <div className="flex flex-wrap items-center gap-3">
                <button type="button" className={`${primaryBtn} min-h-10 pl-[22px]`} onClick={onUpload} disabled={loading || missingRequired.length > 0}>
                  {loading ? "Uploading…" : "Upload contacts"}
                </button>
                {missingRequired.length > 0 && <p className="m-0 text-sm text-[var(--op-muted)]">Map required fields: {missingRequired.join(", ")}</p>}
              </div>
            </div>
          )}

          {error && <p className="m-0 text-sm text-destructive">{error}</p>}
          {result && <p className="m-0 text-sm text-[var(--op-ok)]">{result}</p>}
        </section>
      )}

      <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px]">
          <span className="text-base font-semibold">All contacts</span>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{total === null ? "–" : total.toLocaleString()}</div>
          <div className="text-[13px] text-[var(--op-peach)]">Shared across your team</div>
        </div>
        {[
          ["Opted in", "Subscribed share of your audience"],
          ["Customers", "Placed at least one order"],
          ["New leads", "From chatbot and website"],
        ].map(([label, note]) => (
          <div key={label} className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
            <span className="text-base font-semibold">{label}</span>
            <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em] text-[var(--op-line-3)]">–</div>
            <div className="flex items-center gap-2 text-[13px] text-[var(--op-muted)]">
              <Soon />
              {note}
            </div>
          </div>
        ))}
      </section>

      <div className="flex flex-wrap items-start gap-3.5">
        <ContactsTable key={filter.n} initialSearch={filter.q} refreshKey={refreshKey} />

        <div className="flex min-w-0 flex-[1_1_260px] flex-col gap-3.5">
          <RecentImports refreshKey={refreshKey} onImport={() => setPanel("import")} />

          <section aria-label="Sync contacts from code" className="op-ember flex flex-col gap-2.5 rounded-[22px] px-5 py-[18px]">
            <h2 className="m-0 text-base font-semibold">Sync from your stack</h2>
            <p className="m-0 text-[13px] leading-snug text-[#D6CCC6]">Upsert contacts straight from your app with the OpenPing SDK.</p>
            <span className="self-start rounded-full bg-white/12 px-3.5 py-2 text-[13px] font-semibold">Coming soon</span>
          </section>
        </div>
      </div>
    </div>
  );
}

function AddContact({ onAdded, onClose }: { onAdded: () => void; onClose: () => void }) {
  const [name, setName] = useState("");
  const [countryCode, setCountryCode] = useState("");
  const [number, setNumber] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`${API}/contacts`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim(), phone: { country_code: countryCode.trim(), number: number.trim() } }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(formatError(data.detail, "Could not add contact"));
      toast.success(data.message ?? "Contact created");
      setName("");
      setNumber("");
      onAdded();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach the server");
    } finally {
      setBusy(false);
    }
  }

  const field = "min-h-10 rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-sm outline-none focus:border-[#E8A57E] focus:shadow-[0_0_0_4px_rgba(226,86,15,0.12)]";
  return (
    <form onSubmit={submit} aria-label="Add contact" className={`${card} flex flex-wrap items-end gap-3 p-5`}>
      <label className="flex min-w-[200px] flex-[2_1_200px] flex-col gap-1.5 text-[13px] font-medium">
        Name
        <input required value={name} onChange={(e) => setName(e.target.value)} className={field} autoFocus />
      </label>
      <label className="flex w-28 flex-col gap-1.5 text-[13px] font-medium">
        Country code
        <input required inputMode="numeric" placeholder="91" value={countryCode} onChange={(e) => setCountryCode(e.target.value)} className={field} />
      </label>
      <label className="flex min-w-[180px] flex-[2_1_180px] flex-col gap-1.5 text-[13px] font-medium">
        Phone number
        <input required inputMode="tel" value={number} onChange={(e) => setNumber(e.target.value)} className={field} />
      </label>
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className={`${primaryBtn} min-h-10 pl-[22px]`}>{busy ? "Adding…" : "Add contact"}</button>
        <button type="button" onClick={onClose} className={`${outlineBtn} min-h-10`}>Cancel</button>
      </div>
      {error && <p role="alert" className="m-0 w-full text-sm text-destructive">{error}</p>}
    </form>
  );
}

function errorMessage(status: number, detail?: string): React.ReactNode {
  if (status === 401) {
    return (
      <>
        You need to{" "}
        <Link to="/login" className="underline">
          sign in
        </Link>{" "}
        first.
      </>
    );
  }
  return detail ?? "Upload failed";
}

type Upload = { id: string; file_name: string; status: string; contacts: number; rows_done: number; created_at: string };

const UPLOAD_STATUS: Record<string, string> = {
  DONE: "border-[var(--op-ok-line)] bg-[var(--op-ok-bg)] text-[var(--op-ok)]",
  IMPORTING: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  FAILED: "border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] text-[var(--op-bad)]",
  EXPIRED: "border-transparent bg-[var(--op-chip)] text-[var(--op-muted)]",
};

// Files imported here, newest first. Campaigns that pick contacts by hand save a "Selected
// contacts" list of their own (api/modules/broadcasts); those are not imports, so they're hidden.
function RecentImports({ refreshKey, onImport }: { refreshKey: number; onImport: () => void }) {
  const [uploads, setUploads] = useState<Upload[] | null>(null);
  useEffect(() => {
    fetch(`${API}/contacts/uploads?limit=50`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : { uploads: [] }))
      .then((d) => setUploads((d.uploads ?? []).filter((u: Upload) => u.file_name !== "Selected contacts").slice(0, 5)))
      .catch(() => setUploads([]));
  }, [refreshKey]);
  return (
    <section aria-label="Recent imports" className={`${card} flex flex-col gap-3 px-5 py-[18px]`}>
      <div className="flex items-baseline justify-between">
        <h2 className="m-0 text-base font-semibold">Recent imports</h2>
        <button type="button" onClick={onImport} className="cursor-pointer border-0 bg-transparent p-0 text-xs font-semibold text-[#C2410C] hover:underline">Import CSV</button>
      </div>
      {uploads === null ? (
        <p className="m-0 text-[13px] text-[var(--op-muted)]">Loading…</p>
      ) : uploads.length ? (
        <ul className="m-0 flex list-none flex-col p-0">
          {uploads.map((u) => (
            <li key={u.id} className="flex items-center gap-3 border-b border-[var(--op-chip)] py-2.5 last:border-b-0">
              <span className="flex size-9 flex-none items-center justify-center rounded-xl bg-[var(--op-peach-2)]">
                <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M7.5 3.5h6l5 5v10a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2zM13.5 3.5v5h5" /></svg>
              </span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-[13px] font-semibold" title={u.file_name}>{u.file_name}</span>
                <span className="text-xs text-[var(--op-muted)]">
                  {u.contacts.toLocaleString()} {u.contacts === 1 ? "contact" : "contacts"} · {new Date(u.created_at).toLocaleDateString([], { day: "numeric", month: "short" })}
                </span>
              </span>
              <span className={`flex-none rounded-md border px-2 py-0.5 text-[11px] font-semibold ${UPLOAD_STATUS[u.status] ?? UPLOAD_STATUS.EXPIRED}`} title={u.status === "EXPIRED" ? "Its campaigns are done, so the list is no longer kept for sending" : undefined}>
                {u.status.charAt(0) + u.status.slice(1).toLowerCase()}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 rounded-2xl bg-[var(--op-peach-3)] px-4 py-5 text-center text-[13px] text-[var(--op-muted)] shadow-[inset_0_0_0_1px_var(--op-peach-line-2)]">No files imported yet. Import a CSV or Excel file to add many contacts at once.</p>
      )}
    </section>
  );
}
