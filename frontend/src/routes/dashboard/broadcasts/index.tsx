import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { EyeIcon, MegaphoneIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { totals } from "@/lib/overview-stats";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Pager, PageHeader, PlusDisc, Skeleton, SkeletonRows, card, outlineBtn, primaryBtn, usePage } from "@/components/op";
import {
  BROADCAST_STATUS_STYLES,
  broadcastStatusLabel,
  DeliveryBar,
  RefreshButton,
  type Broadcast,
  type Counts,
} from "./-delivery";

export const Route = createFileRoute("/dashboard/broadcasts/")({
  component: BroadcastsPage,
});

type Row = Broadcast & { counts: Counts; delivery_outcome?: string };

// ponytail: the list endpoint's max page; add paging when accounts outgrow 200 campaigns.
const LIMIT = 200;
// Poll while broadcasts are active; stop when none are in flight.
const POLL_MS = 4000;
const PAGE = 25;
const IN_FLIGHT = new Set(["QUEUED", "SENDING", "WAITING"]);

const VIEWS = {
  all: { label: "All", match: () => true },
  scheduled: { label: "Scheduled", match: (b: Row) => b.status === "QUEUED" && new Date(b.run_after) > new Date() },
  sending: { label: "Sending", match: (b: Row) => b.status === "SENDING" || b.status === "WAITING" || (b.status === "QUEUED" && new Date(b.run_after) <= new Date()) },
  finished: { label: "Finished", match: (b: Row) => b.status === "COMPLETED" && !b.counts.FAILED },
  attention: { label: "Needs attention", match: (b: Row) => b.status === "FAILED" || b.status === "PAUSED" || !!b.counts.FAILED || !!b.counts.IN_FLIGHT },
} as const;
type View = keyof typeof VIEWS;

const th = "border-y border-[var(--op-line-2)] px-3 py-2.5 text-left font-medium";
const titleCase = (s: string) => `${s[0]?.toUpperCase() ?? ""}${s.slice(1).toLowerCase()}`;
const td = "border-b border-[var(--op-chip)] px-3 py-2.5";

function BroadcastsPage() {
  const navigate = useNavigate();
  const [broadcasts, setBroadcasts] = useState<Row[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [view, setView] = useState<View>("all");
  const [query, setQuery] = useState("");
  const [tick, setTick] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  // Set only by the button: a failed background poll stays quiet, a failed click must say so.
  const clicked = useRef(false);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;

    async function load() {
      let active = false;
      try {
        const res = await fetch(`${API}/broadcasts?limit=${LIMIT}`, { credentials: "include" });
        const data = await res.json().catch(() => ({}));
        if (cancelled) return;
        if (!res.ok) throw new Error(formatError(data.detail, "Could not load campaigns"));
        const rows: Row[] = data.broadcasts ?? [];
        setBroadcasts(rows);
        setTotal(data.total ?? rows.length);
        setLoadError("");
        active = rows.some((b) => IN_FLIGHT.has(b.status));
      } catch (e) {
        if (cancelled) return;
        const message = e instanceof Error ? e.message : "Could not load campaigns";
        setLoadError(message);
        if (clicked.current) toast.error(message);
      } finally {
        if (!cancelled) {
          setLoading(false);
          setRefreshing(false);
          clicked.current = false;
        }
        // Keep polling only while something is sending or queued, as the comment above intends.
        if (!cancelled && active) timer = setTimeout(load, POLL_MS);
      }
    }

    load();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [tick]);

  function refresh() {
    clicked.current = true;
    setRefreshing(true);
    setTick((t) => t + 1);
  }

  const sending = broadcasts.filter((b) => IN_FLIGHT.has(b.status)).length;
  const t = totals(broadcasts);
  const readRate = t.sent + t.failed ? Math.round((t.read / (t.sent + t.failed)) * 100) : null;
  const q = query.trim().toLowerCase();
  const shown = broadcasts.filter(
    (b) => VIEWS[view].match(b) && (!q || b.name.toLowerCase().includes(q) || b.template_name.toLowerCase().includes(q)),
  );
  const [wanted, setPage] = usePage(`${view}|${q}`);
  // A poll can shrink the filtered list under the page being read.
  const page = Math.min(wanted, Math.max(0, Math.ceil(shown.length / PAGE) - 1));
  const visible = shown.slice(page * PAGE, (page + 1) * PAGE);
  const fmt = (n: number) => (loading ? <Skeleton className="my-1 h-8 w-20" /> : n.toLocaleString());

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader
        title="Campaigns"
        subtitle={`Approved templates sent to a list of contacts.${sending > 0 ? ` ${sending} still sending.` : ""}`}
      >
        <Link to="/dashboard/broadcasts/new" className={primaryBtn}>
          <PlusDisc />
          New campaign
        </Link>
        <RefreshButton busy={refreshing} onClick={refresh} className={outlineBtn} />
      </PageHeader>

      <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-2 rounded-[22px] px-5 py-[18px]">
          <span className="text-[15px] font-semibold">Campaigns</span>
          <span className="op-display text-[40px] leading-none font-semibold tracking-[-0.04em]">{fmt(total)}</span>
          <span className="text-[13px] text-[var(--op-peach)]">{total > LIMIT ? `Showing the latest ${LIMIT}` : "All time"}</span>
        </div>
        {[
          { label: "Messages sent", value: fmt(t.sent), note: loading ? "" : `${t.failed.toLocaleString()} failed` },
          { label: "Read rate", value: loading ? fmt(0) : readRate === null ? "–" : `${readRate}%`, note: loading ? "" : `${t.read.toLocaleString()} read` },
          { label: "Scheduled", value: fmt(broadcasts.filter(VIEWS.scheduled.match).length), note: "Waiting for their send time" },
        ].map((s) => (
          <div key={s.label} className={`${card} flex flex-col gap-2 px-5 py-[18px]`}>
            <span className="text-[15px] font-semibold">{s.label}</span>
            <span className="op-display text-[40px] leading-none font-semibold tracking-[-0.04em]">{s.value}</span>
            <span className="text-[13px] text-[var(--op-rust)]">{s.note}</span>
          </div>
        ))}
      </section>

      <section aria-label="Campaign list" className={`${card} flex min-w-0 flex-col pt-4 pb-1.5`}>
        <div className="flex flex-wrap items-center justify-between gap-2.5 px-[18px] pb-3">
          <label className="op-search flex min-h-9 min-w-0 flex-[0_1_240px] items-center gap-[7px] rounded-full bg-[var(--op-field)] px-3 text-[13px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]">
            <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
            <span className="sr-only">Search campaigns</span>
            <input type="search" placeholder="Search name or template" value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] text-[var(--op-ink)] outline-none" />
          </label>
          <div role="radiogroup" aria-label="Filter campaigns" className="flex max-w-full overflow-x-auto rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]">
            {(Object.keys(VIEWS) as View[]).map((key) => {
              const on = view === key;
              const count = broadcasts.filter(VIEWS[key].match).length;
              return (
                <button
                  key={key}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => setView(key)}
                  className={`flex min-h-8 cursor-pointer items-center gap-[5px] rounded-full border-0 px-3 text-xs font-medium whitespace-nowrap text-[var(--op-ink)] ${on ? "bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent"}`}
                >
                  {VIEWS[key].label}
                  <span className={key === "attention" && count ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}>{loading ? "–" : count}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] border-collapse text-[13px]">
            <thead>
              <tr className="text-[var(--op-muted)]">
                <th className={`${th} pl-[18px]`}>Campaign</th>
                <th className={th}>Template</th>
                <th className={th}>Status</th>
                <th className={`${th} text-right`}>Recipients</th>
                <th className={`${th} w-[260px]`}>Delivery</th>
                <th className={`${th} w-10 pr-[18px]`}><span className="sr-only">View</span></th>
              </tr>
            </thead>
            <tbody>
              {visible.map((b) => (
                <tr
                  key={b.id}
                  onClick={() => navigate({ to: "/dashboard/broadcasts/$id", params: { id: String(b.id) } })}
                  className="cursor-pointer hover:bg-[var(--op-chip)]"
                >
                  <td className={`${td} pl-[18px]`}>
                    <span className="flex min-w-0 items-center gap-3">
                      <span aria-hidden="true" className="flex size-10 flex-none items-center justify-center rounded-[12px] bg-[var(--op-peach)] text-[var(--op-rust)]">
                        <MegaphoneIcon className="size-[18px]" strokeWidth={1.8} />
                      </span>
                      <span className="flex min-w-0 flex-col">
                        <span className="text-sm font-medium break-words text-[var(--op-ink)]">{b.name}</span>
                        <span className="text-xs text-[var(--op-muted)]">
                          {new Date(b.run_after).toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" })}
                        </span>
                      </span>
                    </span>
                  </td>
                  <td className={td}>
                    <span className="flex min-w-0 flex-col">
                      <span className="text-[13px] break-all text-[var(--op-ink)]">{b.template_name}</span>
                      <span className="text-xs text-[var(--op-muted)]">{titleCase(b.category)}</span>
                    </span>
                  </td>
                  <td className={td}>
                    <span className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${BROADCAST_STATUS_STYLES[b.status] ?? ""}`}>
                      {broadcastStatusLabel(b)}
                    </span>
                  </td>
                  <td className={`${td} text-right tabular-nums`}>{b.total.toLocaleString()}</td>
                  <td className={td}>
                    <DeliveryBar counts={b.counts} total={b.total} />
                  </td>
                  <td className={`${td} pr-[18px]`}>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Link
                          to="/dashboard/broadcasts/$id"
                          params={{ id: String(b.id) }}
                          aria-label={`View details for ${b.name}`}
                          onClick={(e) => e.stopPropagation()}
                          className="flex size-8 items-center justify-center rounded-full border border-[var(--op-line-3)] text-[var(--op-ink)] hover:border-[#C2410C] hover:text-[#C2410C]"
                        >
                          <EyeIcon aria-hidden="true" className="size-4" />
                        </Link>
                      </TooltipTrigger>
                      <TooltipContent side="left">View campaign details</TooltipContent>
                    </Tooltip>
                  </td>
                </tr>
              ))}
              {!shown.length && loading && (
                <tr>
                  <td colSpan={6} className="px-[18px]"><SkeletonRows n={5} avatar={30} /></td>
                </tr>
              )}
              {!shown.length && !loading && (
                <tr>
                  <td colSpan={6} className="px-6 py-12 text-center text-[var(--op-muted)]">
                    {loadError ? (
                      <span className="text-destructive">{loadError}</span>
                    ) : broadcasts.length ? (
                      "No campaigns match this filter."
                    ) : (
                      <span className="flex flex-col items-center gap-3">
                        No campaigns yet.
                        <Link to="/dashboard/broadcasts/new" className={`${primaryBtn} min-h-10 pl-[22px] text-[13px]`}>Create your first campaign</Link>
                      </span>
                    )}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {shown.length > PAGE && <Pager page={page} size={PAGE} count={visible.length} total={shown.length} onPage={setPage} />}
      </section>
    </div>
  );
}
