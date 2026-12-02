import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Avatar, Pager, Skeleton, SkeletonRows, confirmAction } from "@/components/op";
import { TemplatePreview } from "@/components/template-preview";
import type { TemplateComponents } from "@/lib/template-preview";
import {
  BROADCAST_STATUS_STYLES,
  broadcastStatusLabel,
  DeliveryBar,
  RefreshButton,
  recipientStatusLabel,
  RECIPIENT_STATUS_ORDER,
  RECIPIENT_STATUS_STYLES,
  type Broadcast,
  type Counts,
} from "./-delivery";

export const Route = createFileRoute("/dashboard/broadcasts/$id")({
  component: BroadcastPage,
});

type Detail = Broadcast & {
  completed_at: string | null;
  on_limit: string;
};

type Recipient = {
  id: string;
  name: string | null;
  phone: string;
  status: string;
  message_id: string | null;
  sent_at: string | null;
  updated_at: string | null;
  error_code: number | null;
  error: string | null;
  error_label: string | null;
};

// ClickHouse sends UTC times as "YYYY-MM-DD HH:mm:ss.SSS" with no zone.
const when = (v: string | null) =>
  v ? new Date(`${v.replace(" ", "T")}Z`).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "—";

const POLL_MS = 4000;
// Poll recipient states after fan-out ends because delivery/read webhooks can arrive later.
const SETTLED = new Set(["COMPLETED", "FAILED", "CANCELLED"]);
// Bound polling when delivery webhooks never arrive; reload to resume.
const MAX_POLLS = 150; // ~10 minutes
const PAGE = 50;

function BroadcastPage() {
  const { id } = Route.useParams();
  const [broadcast, setBroadcast] = useState<Detail | null>(null);
  const [counts, setCounts] = useState<Counts>({});
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [templateComponents, setTemplateComponents] = useState<TemplateComponents | null>(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const [filter, setFilter] = useState("ALL");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [recipientsTotal, setRecipientsTotal] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  // Set only by the button: a failed background poll stays quiet, a failed click must say so.
  const clicked = useRef(false);

  useEffect(() => {
    const t = setTimeout(() => {
      setSearch(query.trim());
      setPage(0);
    }, 300);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    let cancelled = false;
    let stop = false;
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
    if (filter !== "ALL") params.set("status", filter);
    if (search) params.set("q", search);
    let loading = false;
    let loaded = false;

    async function load() {
      loading = true;
      try {
        const res = await fetch(`${API}/broadcasts/${id}?${params}`, {
          credentials: "include",
        });
        const data = await res.json().catch(() => ({}));
        if (cancelled) return;
        if (!res.ok) throw new Error(formatError(data.detail, "Could not load broadcast"));
        setBroadcast(data.broadcast);
        setCounts(data.counts ?? {});
        setTemplateComponents(data.template_components ?? null);
        setRecipients(data.recipients ?? []);
        setRecipientsTotal(data.recipients_total ?? 0);
        // Recipients move between statuses while a filter is on, so this page can empty out.
        if (!data.recipients?.length && page > 0) setPage(Math.max(0, Math.ceil((data.recipients_total ?? 0) / PAGE) - 1));
        setLoadError("");
        loaded = true;
        stop =
          SETTLED.has(data.broadcast?.status) &&
          !(data.counts?.PENDING ?? 0) &&
          !(data.counts?.IN_FLIGHT ?? 0) &&
          !(data.counts?.SENT ?? 0);
      } catch (e) {
        if (!cancelled) {
          const message = e instanceof Error ? e.message : "Could not load broadcast";
          setLoadError(message);
          if (clicked.current) toast.error(message);
          // The rows on screen belong to the previous filter or search, so they'd read as matches.
          else if (!loaded) {
            setRecipients([]);
            setRecipientsTotal(0);
          }
        }
      } finally {
        loading = false;
        if (!cancelled) {
          setRefreshing(false);
          clicked.current = false;
        }
      }
    }

    load();
    let polls = 0;
    // Listing pending recipients reads every id in the campaign, too heavy to repeat: Refresh updates it.
    const timer = filter === "PENDING" && !search ? undefined : setInterval(() => {
      polls += 1;
      if (stop || polls > MAX_POLLS) clearInterval(timer);
      else if (!loading) load();
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [id, tick, page, filter, search]);

  function refresh() {
    clicked.current = true;
    setRefreshing(true);
    setTick((t) => t + 1);
  }

  async function onRetry(includeUnknown = false) {
    if (
      includeUnknown &&
      !(await confirmAction(
        "Send again to unconfirmed recipients?",
        `${unknown} recipient(s) were handed to WhatsApp but their outcome was ` +
          "never recorded. Meta may already have delivered them. Re-sending " +
          "could send a duplicate and will be charged again.",
        "Send again",
      ))
    ) {
      return;
    }
    await act(`retry${includeUnknown ? "?include_unknown=true" : ""}`, "Resuming");
  }

  async function onCancel() {
    if (
      !(await confirmAction(
        "Cancel this broadcast?",
        "Recipients not yet sent to will never be messaged, and it cannot be resumed.",
        "Cancel broadcast",
      ))
    ) {
      return;
    }
    await act("cancel", "Cancelled");
  }

  async function act(path: string, fallback: string) {
    setBusy(true);
    try {
      const res = await fetch(`${API}/broadcasts/${id}/${path}`, {
        method: "POST",
        credentials: "include",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        toast.error(formatError(data.detail, "Could not update the broadcast"));
        return;
      }
      toast.success(data.message ?? fallback);
      setTick((t) => t + 1);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setBusy(false);
    }
  }

  const pending = counts.PENDING ?? 0;
  const unknown = counts.IN_FLIGHT ?? 0;
  const status = broadcast?.status ?? "";
  const idle = !!broadcast && status !== "SENDING" && status !== "CANCELLED";
  const scheduled =
    broadcast && status === "QUEUED" && new Date(broadcast.run_after) > new Date();

  const sent = (counts.SENT ?? 0) + (counts.DELIVERED ?? 0) + (counts.READ ?? 0);
  const delivered = (counts.DELIVERED ?? 0) + (counts.READ ?? 0);
  const pct = (n: number, of: number) => (of ? `${Math.round((n / of) * 100)}%` : "–");
  const present = RECIPIENT_STATUS_ORDER.filter((st) => counts[st] || st === filter);
  const pill = "flex min-h-10 cursor-pointer items-center rounded-full border-[1.5px] px-4 text-[13px] font-semibold no-underline disabled:opacity-50";

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 items-start gap-3">
          <Link to="/dashboard/broadcasts" aria-label="Back to campaigns" className="mt-1.5 flex size-10 flex-none items-center justify-center rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)]">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="m15 6-6 6 6 6" /></svg>
          </Link>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="op-display m-0 text-[30px] leading-tight font-bold tracking-[0.011em] break-words">{broadcast?.name ?? "Campaign"}</h1>
              {broadcast && !scheduled && (
                <span className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${BROADCAST_STATUS_STYLES[broadcast.status] ?? ""}`}>
                  {broadcastStatusLabel(broadcast)}
                </span>
              )}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] text-[var(--op-muted)]">
              {broadcast ? (
                <>
                  <span className="font-mono text-[13px] text-[var(--op-ink-2)]">{broadcast.template_name}</span>
                  <span>· {broadcast.category.toLowerCase()} · {broadcast.language}</span>
                  <span>· {new Date(broadcast.run_after).toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" })}</span>
                  {scheduled && <span className="rounded-md bg-[var(--op-warn-bg)] px-2 py-0.5 text-xs font-semibold text-[var(--op-warn)]">Scheduled</span>}
                </>
              ) : loadError ? (
                <span className="text-destructive">{loadError}</span>
              ) : (
                <Skeleton className="h-3.5 w-64" />
              )}
            </div>
            {broadcast?.status_reason && (
              <p className={`m-0 mt-1.5 text-[14px] ${broadcast.status === "FAILED" ? "text-[var(--op-bad)]" : "text-[var(--op-warn)]"}`}>{broadcast.status_reason}</p>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {status === "QUEUED" || status === "SENDING" || status === "WAITING" ? (
            <button type="button" className={`${pill} border-[var(--op-rust)] bg-transparent text-[var(--op-rust)]`} onClick={() => act("pause", "Paused")} disabled={busy}>Pause</button>
          ) : null}
          {pending > 0 && (status === "PAUSED" || status === "FAILED") ? (
            <button type="button" className={`${pill} border-[#C2410C] bg-[#C2410C] text-white`} onClick={() => onRetry()} disabled={busy}>{`Resume ${pending} pending`}</button>
          ) : null}
          {unknown > 0 && idle ? (
            <button type="button" className={`${pill} border-[var(--op-rust)] bg-transparent text-[var(--op-rust)]`} onClick={() => onRetry(true)} disabled={busy}>{`Re-send ${unknown} unknown`}</button>
          ) : null}
          {status === "QUEUED" || status === "SENDING" || status === "WAITING" || status === "PAUSED" ? (
            <button type="button" className={`${pill} border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] text-[var(--op-bad)]`} onClick={onCancel} disabled={busy}>Cancel</button>
          ) : null}
          <RefreshButton busy={refreshing} onClick={refresh} className={`${pill} border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)]`} />
          {broadcast ? (
            <a href={`${API}/broadcasts/${id}/export.csv`} download className={`${pill} border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)]`}>Export CSV</a>
          ) : null}
        </div>
      </header>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
      <div className="flex min-w-0 flex-col gap-4">
      <section aria-label="Delivery numbers" className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-2 rounded-[22px] px-5 py-[18px]">
          <span className="text-[15px] font-semibold">Recipients</span>
          <span className="op-display text-[40px] leading-none font-semibold tracking-[-0.04em]">{broadcast ? broadcast.total.toLocaleString() : <Skeleton className="my-1 h-8 w-20 bg-white/15!" />}</span>
          <span className="text-[13px] text-[var(--op-peach)]">{pending ? `${pending.toLocaleString()} still pending` : "Everyone in the list"}</span>
        </div>
        {[
          { label: "Sent", value: sent },
          { label: "Delivered", value: delivered },
          { label: "Read", value: counts.READ ?? 0 },
          { label: "Failed", value: counts.FAILED ?? 0 },
        ].map((x) => (
          <div key={x.label} className="flex flex-col gap-2 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-5 py-[18px]">
            <span className="text-[15px] font-semibold">{x.label}</span>
            <span className={`op-display text-[40px] leading-none font-semibold tracking-[-0.04em] ${x.label === "Failed" && x.value ? "text-[var(--op-bad)]" : ""}`}>{broadcast ? x.value.toLocaleString() : <Skeleton className="my-1 h-8 w-20" />}</span>
            <span className="text-[13px] text-[var(--op-rust)]">{pct(x.value, broadcast?.total ?? 0)} of recipients{x.label === "Failed" && counts.SKIPPED ? ` · ${counts.SKIPPED} skipped` : ""}</span>
          </div>
        ))}
      </section>

      <section aria-label="Delivery breakdown" className="flex flex-col gap-3 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-[22px] py-5">
        <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">Delivery</h2>
        <DeliveryBar counts={counts} total={broadcast?.total ?? 0} />
        <p className="m-0 text-xs leading-relaxed text-[var(--op-muted)]">
          <strong>Sent</strong> means Meta accepted the message. <strong>Delivered</strong> and <strong>read</strong> arrive later, by
          webhook, and a sent message can still turn into a failure then, most often Meta's per-person marketing cap.
          {unknown > 0 ? (
            <>
              {" "}
              <strong>Unknown</strong> means a send was interrupted after the recipient was handed to WhatsApp but before the result
              was written down; re-sending one may duplicate it.
            </>
          ) : null}
          {counts.SKIPPED ? (
            <>
              {" "}
              <strong>Skipped</strong> recipients were not messaged:{" "}
              they opted out after the campaign was created.
            </>
          ) : null}
        </p>
      </section>


      <section aria-label="Recipients" className="flex min-w-0 flex-col overflow-hidden rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)]">
        <div className="flex flex-wrap items-center justify-between gap-2.5 px-[18px] pt-5 pb-4">
          <div>
            <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">Recipients</h2>
            <p className="m-0 mt-0.5 text-xs text-[var(--op-muted)]">A failure here is per person; the rest of the campaign is unaffected.{filter === "PENDING" && !search ? " Press Refresh to update this list." : ""}</p>
          </div>
          <label className="flex min-h-9 w-full max-w-[240px] items-center gap-2 rounded-full bg-[var(--op-field)] px-3 shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]">
            <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
            <span className="sr-only">Search recipients</span>
            <input type="search" placeholder="Search name or number" maxLength={100} value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] outline-none" />
          </label>
        </div>
        {loadError && recipients.length > 0 && (
          <p role="alert" className="m-0 mx-[18px] mb-3 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-[13px] text-[var(--op-bad)]">{loadError} This list may be out of date.</p>
        )}
        {present.length > 1 && (
          <div role="group" aria-label="Filter recipients" className="flex flex-wrap gap-1.5 px-[18px] pb-3">
            {(["ALL", ...present] as string[]).map((st) => (
              <button
                key={st}
                type="button"
                aria-pressed={filter === st}
                onClick={() => {
                  setFilter(st);
                  setPage(0);
                }}
                className={`flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-[13px] font-semibold ${filter === st ? "border-[var(--op-ink)] bg-[var(--op-solid)] text-white" : "border-[var(--op-line)] bg-[var(--op-card)] text-[var(--op-ink)]"}`}
              >
                {st === "ALL" ? "All" : recipientStatusLabel(st).charAt(0) + recipientStatusLabel(st).slice(1).toLowerCase()}
                <span className="text-[11px] opacity-70">{(st === "ALL" ? (broadcast?.total ?? 0) : (counts[st] ?? 0)).toLocaleString()}</span>
              </button>
            ))}
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[860px] border-collapse text-[13px]">
            <thead>
              <tr className="text-left text-[var(--op-muted)]">
                <th className="border-y border-[var(--op-line-2)] py-2.5 pr-3 pl-[18px] font-medium">Name</th>
                <th className="border-y border-[var(--op-line-2)] px-3 py-2.5 font-medium">Phone</th>
                <th className="border-y border-[var(--op-line-2)] px-3 py-2.5 font-medium">Status</th>
                <th className="border-y border-[var(--op-line-2)] px-3 py-2.5 font-medium">Sent</th>
                <th className="border-y border-[var(--op-line-2)] px-3 py-2.5 font-medium">Last update</th>
                <th className="border-y border-[var(--op-line-2)] py-2.5 pr-[18px] pl-3 font-medium">Note</th>
              </tr>
            </thead>
            <tbody>
              {recipients.map((r) => (
                <tr key={r.id}>
                  <td className="border-b border-[var(--op-chip)] py-2.5 pr-3 pl-[18px]">
                    <span className="flex items-center gap-3">
                      <Avatar name={r.name ?? r.phone} size={34} />
                      <span className="font-semibold">{r.name ?? "—"}</span>
                    </span>
                  </td>
                  <td className="border-b border-[var(--op-chip)] px-3 py-2.5 whitespace-nowrap tabular-nums">+{r.phone}</td>
                  <td className="border-b border-[var(--op-chip)] px-3 py-2.5">
                    <span className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold ${RECIPIENT_STATUS_STYLES[r.status] ?? ""}`}>{recipientStatusLabel(r.status)}</span>
                  </td>
                  <td className="border-b border-[var(--op-chip)] px-3 py-2.5 whitespace-nowrap text-[var(--op-muted)]">{when(r.sent_at)}</td>
                  <td className="border-b border-[var(--op-chip)] px-3 py-2.5 whitespace-nowrap text-[var(--op-muted)]">{when(r.updated_at)}</td>
                  <td className="max-w-[360px] border-b border-[var(--op-chip)] py-2.5 pr-[18px] pl-3 text-xs text-[var(--op-muted)]">
                    {r.error_label ? (
                      <span className={r.status === "SKIPPED" ? "" : "text-[var(--op-bad)]"} title={r.error ?? undefined}>
                        {r.error_label}
                      </span>
                    ) : (
                      <span title={r.message_id ?? undefined}>—</span>
                    )}
                  </td>
                </tr>
              ))}
              {!recipients.length && (
                <tr>
                  {!broadcast && !loadError ? (
                    <td colSpan={6} className="px-[18px]"><SkeletonRows n={5} avatar={34} /></td>
                  ) : (
                    <td colSpan={6} className="h-24 text-center text-[var(--op-muted)]">
                      {loadError ? <span className="text-destructive">{loadError}</span> : "No recipients match."}
                    </td>
                  )}
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {recipientsTotal > PAGE && <Pager page={page} size={PAGE} count={recipients.length} total={recipientsTotal} onPage={setPage} />}
      </section>
      </div>

        <aside className="flex flex-col gap-4 xl:sticky xl:top-4">
        <section aria-label="Message sent" className="flex flex-col gap-3 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-[22px] py-5">
          <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">Message sent</h2>
          {templateComponents ? (
            <TemplatePreview components={templateComponents} inbox />
          ) : broadcast ? (
            <p className="m-0 text-xs text-[var(--op-muted)]">The template <span className="font-mono">{broadcast.template_name}</span> is no longer available.</p>
          ) : (
            <Skeleton className="h-32 w-full" />
          )}
        </section>
        {broadcast && (
          <section aria-label="Campaign details" className="rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-[22px] py-5">
            <h2 className="m-0 mb-3 text-[17px] font-semibold tracking-[-0.01em]">Details</h2>
            <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2.5 text-[13px]">
              {[
                ["Template", <span className="font-mono text-[12px]">{broadcast.template_name}</span>],
                ["Category", broadcast.category.charAt(0) + broadcast.category.slice(1).toLowerCase()],
                ["Language", broadcast.language],
                ["Recipients", broadcast.total.toLocaleString()],
                ["Created", new Date(broadcast.created_at).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })],
                ["Started", new Date(broadcast.run_after).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })],
                ["Finished", broadcast.completed_at ? new Date(broadcast.completed_at).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "—"],
                ["At Meta's limit", broadcast.on_limit === "skip" ? "Skip the person" : "Wait and retry"],
              ].map(([label, value]) => (
                <div key={label as string} className="contents">
                  <dt className="text-[var(--op-muted)]">{label}</dt>
                  <dd className="m-0 truncate text-right font-medium">{value}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}
        </aside>
      </div>
    </div>
  );
}
