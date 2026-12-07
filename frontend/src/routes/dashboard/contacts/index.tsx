import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { toast } from "sonner";
import { PageHeader, PlusDisc, Skeleton, SkeletonRows, Soon, card, outlineBtn, primaryBtn } from "@/components/op";
import { CountryPicker } from "@/components/country-picker";
import { COUNTRIES } from "@/lib/countries";
import { ContactsTable } from "./-contacts-table";
import { ImportContacts } from "./-import-contacts";

export const Route = createFileRoute("/dashboard/contacts/")({
  validateSearch: (search: Record<string, unknown>): { q?: string } => ({
    q: typeof search.q === "string" ? search.q : undefined,
  }),
  component: ContactsPage,
});

function ContactsPage() {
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

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader title="Contacts" subtitle="Everyone who has said hello, in one place. The full CRM, with custom fields and filters, is in the Enterprise Edition.">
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
          <ImportContacts onDone={() => setRefreshKey((k) => k + 1)} />
        </section>
      )}

      <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px]">
          <span className="text-base font-semibold">All contacts</span>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{total === null ? <Skeleton className="my-[5px] h-10 w-24" /> : total.toLocaleString()}</div>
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

const INDIA = COUNTRIES.find((c) => c.iso === "IN")!;

function AddContact({ onAdded, onClose }: { onAdded: () => void; onClose: () => void }) {
  const [name, setName] = useState("");
  const [country, setCountry] = useState(INDIA);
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
        body: JSON.stringify({ name: name.trim(), phone: { country_code: country.dial, number: number.trim() } }),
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
      <div className="w-32">
        <CountryPicker
          label="Country code"
          selected={country}
          onPick={setCountry}
          input={`${field} w-full`}
          show={(c) => <><span className="tabular-nums">+{c.dial}</span> <span className="text-[var(--op-muted)]">{c.iso}</span></>}
        />
      </div>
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
        <SkeletonRows n={3} avatar={36} />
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
