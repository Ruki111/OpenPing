import { useEffect, useState } from "react";
import { Link, useNavigate } from "@tanstack/react-router";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Chip, Avatar, card, confirmAction } from "@/components/op";

type Contact = {
  id: string;
  name: string;
  phone: { country_code: string; number: string };
  instagram_username: string | null;
  facebook_user_id: string | null;
  opted_out: boolean;
  /* Stopped marketing in WhatsApp: marketing sends skip them, other messages still go. */
  marketing_stopped: boolean;
};

const PAGE = 10;
const th = "border-y border-[var(--op-line-2)] px-3 py-2.5 font-medium";
const td = "border-b border-[var(--op-chip)] px-3 py-[9px]";

/* Manual opt-out uses the same phone-wide flag as STOP replies, covering every list. */
function OptOutToggle({ contact }: { contact: Contact }) {
  const [optedOut, setOptedOut] = useState(contact.opted_out);
  const [busy, setBusy] = useState(false);

  async function toggle() {
    if (!optedOut && !(await confirmAction(`Opt out ${contact.name}?`, "Broadcasts and inbox replies stop sending to them until you opt them back in.", "Opt out"))) return;
    setBusy(true);
    try {
      const res = await fetch(`${API}/contacts/${contact.id}/opt-out`, {
        method: optedOut ? "DELETE" : "PUT",
        credentials: "include",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) toast.error(formatError(data.detail, "Could not update opt-out"));
      else setOptedOut(data.opted_out);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="flex items-center gap-2">
      {optedOut ? (
        <Chip tone="Opted out">Opted out</Chip>
      ) : contact.marketing_stopped ? (
        <span title="They stopped marketing messages in WhatsApp. Marketing broadcasts skip them; utility messages and inbox replies still go. Only they can resume marketing.">
          <Chip tone="No marketing">No marketing</Chip>
        </span>
      ) : (
        <Chip tone="Subscribed">Subscribed</Chip>
      )}
      <button type="button" onClick={toggle} disabled={busy} aria-label={`${optedOut ? "Opt back in" : "Opt out"} ${contact.name}`} className="inline-flex min-h-7 cursor-pointer items-center rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] px-2.5 text-[11px] font-semibold whitespace-nowrap text-[var(--op-ink-2)] hover:border-[#C2410C] hover:text-[var(--op-rust)] disabled:cursor-default disabled:opacity-50">
        {busy ? "Saving…" : optedOut ? "Opt back in" : "Opt out"}
      </button>
    </span>
  );
}

// Opens (or creates) this person's Inbox conversation. Nothing is sent until you reply.
function MessageButton({ contact }: { contact: Contact }) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  async function open() {
    setBusy(true);
    try {
      const res = await fetch(`${API}/inbox/conversations`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ contact_id: contact.id }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) toast.error(formatError(data.detail, "Could not open the conversation"));
      else navigate({ to: "/dashboard/inbox", search: { c: data.id } });
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setBusy(false);
    }
  }
  return (
    <button type="button" onClick={open} disabled={busy} aria-label={`Message ${contact.name}`} className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-xs font-semibold text-[var(--op-ink)] hover:border-[#C2410C] disabled:opacity-50">
      <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-1A2.5 2.5 0 0 1 4 14.5v-8A2.5 2.5 0 0 1 6.5 4z" /></svg>
      {busy ? "Opening…" : "Message"}
    </button>
  );
}

function PageButton({ dir, disabled, onClick }: { dir: "prev" | "next"; disabled: boolean; onClick: () => void }) {
  const next = dir === "next";
  return (
    <button
      type="button"
      aria-label={next ? "Next page" : "Previous page"}
      disabled={disabled}
      onClick={onClick}
      className={`flex size-9 cursor-pointer items-center justify-center rounded-full disabled:cursor-default disabled:opacity-40 ${next ? "border-0 bg-[var(--op-solid)]" : "border border-[var(--op-line-4)] bg-[var(--op-card)]"}`}
    >
      <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke={next ? "#FFFFFF" : "var(--op-ink)"} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <path d={next ? "m9 6 6 6-6 6" : "m15 6-6 6 6 6"} />
      </svg>
    </button>
  );
}

export function ContactsTable({ refreshKey, initialSearch = "" }: { refreshKey?: number; initialSearch?: string }) {
  const [data, setData] = useState<Contact[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [sortAsc, setSortAsc] = useState<boolean | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState(initialSearch);
  const [debouncedSearch, setDebouncedSearch] = useState(initialSearch);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search), 300);
    return () => clearTimeout(t);
  }, [search]);

  const params = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
  if (debouncedSearch) params.set("q", debouncedSearch);
  if (sortAsc !== null) {
    params.set("sort", "name");
    params.set("order", sortAsc ? "asc" : "desc");
  }
  const request = `${params}#${refreshKey ?? 0}`;
  // Loading until the response for the current page/search/sort has landed.
  const [loaded, setLoaded] = useState("");
  const loading = loaded !== request;

  useEffect(() => {
    fetch(`${API}/contacts?${request.split("#")[0]}`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : { contacts: [], total: 0 }))
      .then((d) => {
        setData(d.contacts ?? []);
        setTotal(d.total ?? 0);
      })
      .catch(() => {
        setData([]);
        setTotal(0);
      })
      .finally(() => setLoaded(request));
  }, [request]);

  const pages = Math.max(1, Math.ceil(total / PAGE));
  const first = total ? page * PAGE + 1 : 0;

  return (
    <section aria-label="Contacts" className={`${card} flex min-w-0 flex-[2.6_1_600px] flex-col overflow-hidden`}>
      <div className="flex flex-wrap items-center justify-between gap-2.5 px-[18px] py-4">
        <label className="flex min-h-9 w-full max-w-[280px] items-center gap-2 rounded-full bg-[var(--op-field)] px-3 shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]">
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
          <span className="sr-only">Search contacts</span>
          <input
            type="search"
            placeholder="Search name, number or handle"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(0); // new search → page 1
            }}
            className="min-w-0 flex-1 border-0 bg-transparent text-[13px] outline-none"
          />
        </label>
        <div className="flex items-center gap-2.5">
          {picked.size > 0 && (
            <span className="flex items-center gap-2 text-[13px] text-[var(--op-ink-3)]">
              {picked.size} selected
              <button type="button" onClick={() => setPicked(new Set())} className="cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-[var(--op-rust)] hover:underline">Clear</button>
            </span>
          )}
          <Link
            to="/dashboard/broadcasts/new"
            search={picked.size ? { contacts: [...picked].join(",") } : {}}
            className="flex min-h-[34px] items-center gap-2 rounded-full bg-[var(--op-solid)] px-3.5 text-[13px] font-semibold text-white no-underline"
          >
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="#FFB27A"><path d="M3.5 11.2 20 4l-6.6 16.3-2.6-6.9z" /></svg>
            {picked.size ? `Send campaign to ${picked.size}` : "Send campaign"}
          </Link>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse text-[13px]">
          <thead>
            <tr className="text-left text-[var(--op-muted)]">
              <th className={`${th} w-10 pl-[18px]`}>
                <input
                  type="checkbox"
                  aria-label="Select everyone on this page"
                  checked={data.length > 0 && data.every((c) => picked.has(c.id))}
                  onChange={(e) => setPicked((prev) => {
                    const next = new Set(prev);
                    data.forEach((c) => (e.target.checked ? next.add(c.id) : next.delete(c.id)));
                    return next;
                  })}
                  className="size-4 cursor-pointer accent-[#C2410C]"
                />
              </th>
              <th className={th}>
                <button
                  type="button"
                  onClick={() => {
                    setSortAsc((s) => !s);
                    setPage(0); // re-sort from page 1
                  }}
                  className="cursor-pointer border-0 bg-transparent p-0 font-medium text-inherit"
                >
                  Name {sortAsc === null ? "↕" : sortAsc ? "↑" : "↓"}
                </button>
              </th>
              <th className={th}>Phone</th>
              <th className={th}>Instagram</th>
              <th className={th}>Broadcasts</th>
              <th className={`${th} pr-[18px]`}><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {data.map((c) => (
              <tr key={c.id} className={picked.has(c.id) ? "bg-[var(--op-peach-5)]" : undefined}>
                <td className={`${td} pl-[18px]`}>
                  <input
                    type="checkbox"
                    aria-label={`Select ${c.name}`}
                    checked={picked.has(c.id)}
                    onChange={(e) => setPicked((prev) => {
                      const next = new Set(prev);
                      if (e.target.checked) next.add(c.id);
                      else next.delete(c.id);
                      return next;
                    })}
                    className="size-4 cursor-pointer accent-[#C2410C]"
                  />
                </td>
                <td className={td}>
                  <span className="flex items-center gap-3">
                    <Avatar name={c.name} />
                    <span className="flex flex-col">
                      <span className="text-sm font-semibold">{c.name}</span>
                      {c.facebook_user_id && <span className="text-xs text-[var(--op-muted)]">Facebook · {c.facebook_user_id}</span>}
                    </span>
                  </span>
                </td>
                <td className={`${td} whitespace-nowrap tabular-nums`}>+{[c.phone?.country_code, c.phone?.number].filter(Boolean).join(" ")}</td>
                <td className={`${td} text-[var(--op-ink-2)]`}>{c.instagram_username ? `@${c.instagram_username}` : "—"}</td>
                <td className={td}>
                  <OptOutToggle key={c.id} contact={c} />
                </td>
                <td className={`${td} pr-[18px] text-right`}>
                  <MessageButton contact={c} />
                </td>
              </tr>
            ))}
            {!data.length && (
              <tr>
                <td colSpan={6} className="h-24 text-center text-[var(--op-muted)]">
                  {loading ? "Loading…" : debouncedSearch ? "No contacts match that search." : "No contacts yet. Add one or import a CSV."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2.5 px-[18px] py-3 text-[13px] text-[var(--op-muted)]">
        <span>
          Showing {first}–{page * PAGE + data.length} of {total.toLocaleString()}
        </span>
        <div className="flex gap-1.5">
          <PageButton dir="prev" disabled={page === 0 || loading} onClick={() => setPage((p) => p - 1)} />
          <PageButton dir="next" disabled={page + 1 >= pages || loading} onClick={() => setPage((p) => p + 1)} />
        </div>
      </div>
    </section>
  );
}
