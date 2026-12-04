import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { TEMPLATES_CHANGED } from "@/lib/inbox-live";
import { Arrow, Pager, PageHeader, PlusDisc, Skeleton, SkeletonRows, card, confirmAction, outlineBtn, primaryBtn, usePage } from "@/components/op";
import { allTemplates } from "@/lib/all-templates";
import { TemplatePreview } from "@/components/template-preview";
import { Dropdown } from "@/components/ui/dropdown";

import { SEND_ICON, StatusChip, TemplateTile, metaLine } from "./-template-parts";
import { TemplateSheet } from "./-template-sheet";
import { STARTERS } from "./-starters";
import {
  ALERT_ICON,
  GROUPS,
  QUALITY,
  ago,
  canFix,
  canUse,
  categoryLabel,
  explain,
  fixLabel,
  lastChanged,
  type Group,
  type Template,
} from "./-template-meta";

export const Route = createFileRoute("/dashboard/templates/")({
  validateSearch: (search: Record<string, unknown>): { t?: string } => ({
    t: typeof search.t === "string" ? search.t : undefined,
  }),
  component: TemplatesPage,
});

const SORTS = [
  ["changed", "Recently changed"],
  ["name", "Name"],
] as const;
type Sort = (typeof SORTS)[number][0];

const PAGE = 20;

const searchText = (t: Template) =>
  [t.name, t.components?.header?.text, t.components?.body?.text].filter(Boolean).join(" ").toLowerCase();

function TemplatesPage() {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [syncedAt, setSyncedAt] = useState<number | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [group, setGroup] = useState<Group>("all");
  const [categories, setCategories] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>("changed");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sheetId, setSheetId] = useState<string | null>(null);
  const { t: linked } = Route.useSearch();
  const navigate = useNavigate();

  // The top-bar search links straight to one template; clear filters so it is in the list,
  // then drop the link so picking the same template again still works.
  useEffect(() => {
    if (!linked) return;
    clearFilters();
    pick({ id: linked } as Template);
    void navigate({ to: "/dashboard/templates", search: {}, replace: true });
  }, [linked, navigate]);

  // Refreshes after a delete or sync keep the current rows on screen until the new list lands.
  useEffect(() => {
    // The open-time sync refetches while the first load may still be running; a late older answer must not win.
    let current = true;
    allTemplates<Template>()
      .then((rows) => {
        if (!current) return;
        setTemplates(rows);
        setLoadError("");
      })
      .catch((e) => {
        if (!current) return;
        setTemplates([]);
        setLoadError(e instanceof Error ? e.message : "Could not load templates");
      })
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [refreshKey]);

  // Templates live on Meta, so pull them in on open instead of waiting for a Sync click.
  useEffect(() => {
    void onSync(true);
  }, []);

  useEffect(() => {
    const reload = () => setRefreshKey((k) => k + 1);
    window.addEventListener(TEMPLATES_CHANGED, reload);
    return () => window.removeEventListener(TEMPLATES_CHANGED, reload);
  }, []);

  async function onDelete(t: Template) {
    const ok = await confirmAction(
      `Delete ${t.name}?`,
      `It's deleted from Meta too, and the name ${t.name} can't be used again for 30 days. Messages already sent aren't affected.`,
      "Delete",
      { danger: true, cancel: "Cancel" },
    );
    if (!ok) return;
    try {
      const res = await fetch(`${API}/templates/${t.id}`, { method: "DELETE", credentials: "include" });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        toast.error(formatError(d.detail, "Could not delete template"));
        return;
      }
      toast.success(`${t.name} was deleted.`);
      setSheetId(null);
      setRefreshKey((k) => k + 1);
    } catch {
      toast.error("Could not reach the server");
    }
  }

  // Reconcile changes and import templates created outside OpenPing.
  // Quiet runs (on page open) skip the "up to date" toast; errors still show so an empty list is explained.
  async function onSync(quiet = false) {
    setSyncing(true);
    try {
      const res = await fetch(`${API}/templates/sync`, { method: "POST", credentials: "include" });
      const data = await res.json().catch(() => ({}));

      if (!res.ok) {
        // Preserve the current list if Meta sync fails.
        toast.error(formatError(data.detail, "Could not sync with Meta"));
        return;
      }

      setSyncedAt(Date.now());
      const updated = data.updated?.length ?? 0;
      const imported = data.imported?.length ?? 0;
      if (quiet && !updated && !imported) return;
      toast.success(updated || imported ? `${updated} updated, ${imported} imported` : "Everything is already up to date");
      setRefreshKey((k) => k + 1);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setSyncing(false);
    }
  }

  const count = (g: Group) => templates.filter((t) => GROUPS[g].match(t.status)).length;
  const n = (g: Group) => (loading ? <Skeleton className="my-[5px] h-10 w-24" /> : count(g).toLocaleString());
  const waiting = count("review");
  const attention = templates.filter((t) => GROUPS.attention.match(t.status));
  const allCategories = useMemo(() => [...new Set(templates.map((t) => t.category))].sort(), [templates]);

  const q = query.trim().toLowerCase();
  const shown = templates
    .filter((t) => GROUPS[group].match(t.status) && (!categories.length || categories.includes(t.category)) && (!q || searchText(t).includes(q)))
    .sort((a, b) => (sort === "name" ? a.name.localeCompare(b.name) : +new Date(lastChanged(b)) - +new Date(lastChanged(a))));

  const [wanted, setPage] = usePage(`${group}|${categories.join()}|${q}|${sort}`);
  const page = Math.min(wanted, Math.max(0, Math.ceil(shown.length / PAGE) - 1));
  const visible = shown.slice(page * PAGE, (page + 1) * PAGE);

  const selected = shown.find((t) => t.id === selectedId) ?? shown[0] ?? templates.find((t) => t.id === selectedId) ?? templates[0];
  const sheet = templates.find((t) => t.id === sheetId);

  function pick(t: Template) {
    setSelectedId(t.id);
    // Narrow screens stack the details under the list, out of sight, so open them as a sheet.
    if (!window.matchMedia("(min-width: 1180px)").matches) setSheetId(t.id);
  }

  function clearFilters() {
    setGroup("all");
    setCategories([]);
    setQuery("");
  }

  const readyPct = templates.length ? Math.round((100 * count("approved")) / templates.length) : 0;

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader
        title="Templates"
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            Messages Meta approves, so you can start chats and send campaigns.
            {waiting > 0 && (
              <span className="rounded-md bg-[var(--op-warn-bg)] px-2 py-0.5 text-xs font-semibold text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">
                {waiting} waiting for Meta
              </span>
            )}
          </span>
        }
      >
        <Link to="/dashboard/templates/new" className={primaryBtn}>
          <PlusDisc />
          New template
        </Link>
        <button type="button" className={outlineBtn} onClick={() => onSync()} disabled={syncing}>
          {syncing ? "Syncing…" : "Sync with Meta"}
        </button>
      </PageHeader>

      <section aria-label="At a glance" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px]">
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">Ready to send</span>
            <button type="button" onClick={() => setGroup("approved")} aria-label="Show approved templates" className="flex size-9 cursor-pointer items-center justify-center rounded-full border-0 bg-white">
              <Arrow light />
            </button>
          </div>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{n("approved")}</div>
          <div className="flex items-center gap-2 text-[13px] text-[var(--op-peach)]">
            <span className="rounded-md border border-[rgba(255,230,213,0.6)] px-[5px] py-px text-[11px] font-bold">{readyPct}%</span>
            Of your templates can be sent
          </div>
        </div>

        <Stat
          label="All templates"
          value={loading ? <Skeleton className="my-[5px] h-10 w-24" /> : templates.length.toLocaleString()}
          chip="✓"
          note={syncedAt ? `Synced with Meta ${ago(new Date(syncedAt).toISOString())}` : "Synced with Meta"}
          aria="Show all templates"
          onGo={() => setGroup("all")}
        />
        <Stat label="In review" value={n("review")} chip="~20 min" note="Usual wait for Meta" aria="Show templates in review" onGo={() => setGroup("review")} />
        <Stat
          label="Needs attention"
          value={n("attention")}
          chip={attention.length ? "Fix" : "0"}
          note={attention.length ? "Rejected or paused" : "All good"}
          aria="Show templates that need attention"
          onGo={() => setGroup("attention")}
          bad={attention.length > 0}
        />
      </section>

      <div className="flex flex-wrap items-start gap-3.5">
        <section aria-label="Your templates" className={`${card} flex min-w-0 flex-[3_1_620px] flex-col pt-4 pb-1.5`}>
          <div className="flex flex-wrap items-center justify-between gap-2.5 px-[18px] pb-3">
            <label className="op-search flex min-h-9 min-w-0 flex-[0_1_240px] items-center gap-[7px] rounded-full bg-[var(--op-field)] px-3 text-[13px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]">
              <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
              <span className="sr-only">Search templates</span>
              <input type="search" placeholder="Search templates" value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] text-[var(--op-ink)] outline-none" />
            </label>
            <div role="radiogroup" aria-label="Status" className="flex max-w-full overflow-x-auto rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]">
              {(Object.keys(GROUPS) as Group[]).map((g) => {
                const on = group === g;
                return (
                  <button key={g} type="button" role="radio" aria-checked={on} onClick={() => setGroup(g)} className={`flex min-h-8 cursor-pointer items-center gap-[5px] rounded-full border-0 px-3 text-xs font-medium whitespace-nowrap text-[var(--op-ink)] ${on ? "bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent"}`}>
                    {GROUPS[g].label}
                    <span className={g === "attention" && count(g) ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}>{loading ? "–" : count(g)}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 px-[18px] pb-3">
            {allCategories.length > 1 &&
              allCategories.map((c) => {
                const on = categories.includes(c);
                return (
                  <button key={c} type="button" aria-pressed={on} onClick={() => setCategories(on ? categories.filter((x) => x !== c) : [...categories, c])} className={`min-h-7 cursor-pointer rounded-full border-0 px-[11px] text-xs font-medium ${on ? "bg-[var(--op-peach-2)] text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-[var(--op-card)] text-[var(--op-ink-2)] shadow-[inset_0_0_0_1px_var(--op-line-4)]"}`}>
                    {categoryLabel(c)}
                  </button>
                );
              })}
            <span className="flex-1" />
            <div className="flex items-center gap-1.5 text-xs text-[var(--op-muted)]">
              <span aria-hidden>Sort by</span>
              <Dropdown<Sort>
                look="pill"
                size="sm"
                aria-label="Sort by"
                value={sort}
                onChange={setSort}
                options={SORTS.map(([id, label]) => ({ value: id, label }))}
                className="w-auto"
                align="end"
                menuClassName="min-w-44"
              />
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-[13px]">
              <thead>
                <tr className="text-left text-[var(--op-muted)]">
                  <th className="border-y border-[var(--op-line-2)] py-2.5 pr-3 pl-[18px] font-medium">Template</th>
                  <th className="border-y border-[var(--op-line-2)] px-3 py-2.5 font-medium">Status</th>
                  <th className="hidden border-y border-[var(--op-line-2)] py-2.5 pr-[18px] pl-3 text-right font-medium sm:table-cell">Updated</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((t) => {
                  const on = selected?.id === t.id;
                  const review = GROUPS.review.match(t.status);
                  const when = review ? `Submitted ${ago(lastChanged(t))}` : ago(lastChanged(t));
                  const quality = t.quality_score ? QUALITY[t.quality_score] : undefined;
                  return (
                    // The inner button keeps keyboard access; its click bubbles up to the row.
                    <tr key={t.id} onClick={() => pick(t)} className={`cursor-pointer ${on ? "bg-[var(--op-peach-4)]" : "hover:bg-[var(--op-chip)]"}`}>
                      <td className={`border-b border-[var(--op-chip)] py-2.5 pr-3 pl-[18px] ${on ? "shadow-[inset_3px_0_0_#E2560F]" : ""}`}>
                        <button type="button" aria-pressed={on} className="flex min-w-0 cursor-pointer items-center gap-3 border-0 bg-transparent p-0 text-left text-inherit">
                          <TemplateTile t={t} />
                          <span className="flex min-w-0 flex-col">
                            <span className="text-sm font-medium break-all text-[var(--op-ink)]">{t.name}</span>
                            <span className="text-xs text-[var(--op-muted)]">{metaLine(t)}</span>
                          </span>
                        </button>
                      </td>
                      <td className="border-b border-[var(--op-chip)] px-3 py-2.5">
                        <span className="flex flex-col items-start gap-[3px]">
                          <StatusChip status={t.status} />
                          {quality && (
                            <span className="flex items-center gap-[5px] text-xs text-[var(--op-muted)]">
                              <span className="size-[7px] rounded-full" style={{ background: quality.dot }} />
                              {quality.label}
                            </span>
                          )}
                          <span className="text-xs text-[var(--op-muted)] sm:hidden">{when}</span>
                        </span>
                      </td>
                      <td className="hidden border-b border-[var(--op-chip)] py-2.5 pr-[18px] pl-3 text-right whitespace-nowrap text-[var(--op-muted)] sm:table-cell">{when}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>

            {!shown.length && (
              <div className="flex flex-col items-center gap-2 px-[18px] py-7 text-center">
                {loading ? (
                  <SkeletonRows n={5} avatar={40} />
                ) : loadError ? (
                  <span className="text-[13px] text-[var(--op-bad)]">{loadError}</span>
                ) : templates.length ? (
                  <>
                    <span className="text-sm font-semibold">{q ? `No templates match "${query.trim()}"` : "Nothing here"}</span>
                    <span className="text-[13px] text-[var(--op-muted)]">{q ? "Try part of the name, or a word from the message." : "No templates match these filters."}</span>
                    <button type="button" onClick={clearFilters} className="mt-1 min-h-8 cursor-pointer rounded-full border-[1.5px] border-[var(--op-rust)] bg-transparent px-3 text-[13px] font-semibold text-[var(--op-rust)]">
                      Clear filters
                    </button>
                  </>
                ) : (
                  <>
                    <span className="text-sm font-semibold">No templates yet</span>
                    <span className="text-[13px] text-[var(--op-muted)]">Create one, or sync to import those already in your Meta account.</span>
                    <Link to="/dashboard/templates/new" className={`${primaryBtn} mt-1 min-h-10 pl-[22px] text-[13px]`}>Create a template</Link>
                  </>
                )}
              </div>
            )}
          </div>

          {shown.length > PAGE && <Pager page={page} size={PAGE} count={visible.length} total={shown.length} onPage={setPage} />}

          <div className="mx-[18px] my-2.5 flex flex-wrap items-center gap-2 rounded-[14px] bg-[var(--op-chip)] px-3.5 py-3 text-xs text-[var(--op-ink-2)]">
            <span className="font-medium">Start from a ready-made one:</span>
            {STARTERS.map((s) => (
              <Link key={s.id} to="/dashboard/templates/new" search={{ starter: s.id }} title={s.meta} className="flex min-h-7 items-center rounded-full bg-[var(--op-card)] px-[11px] text-xs font-medium text-[var(--op-ink)] no-underline shadow-[inset_0_0_0_1px_var(--op-line-4)]">
                {s.title}
              </Link>
            ))}
          </div>
        </section>

        {selected && (
          <aside aria-label="Template details" className="flex min-w-0 flex-[1_1_340px] flex-col gap-3.5">
            <SelectedCard t={selected} onMore={() => setSheetId(selected.id)} />

            {attention.length > 0 && (
              <section aria-label="Needs your attention" className={`${card} flex flex-col px-5 pt-4 pb-2`}>
                <div className="flex items-center justify-between pb-1.5">
                  <h2 className="m-0 text-base font-semibold">Needs your attention</h2>
                  <span className="rounded-full bg-[var(--op-bad-bg)] px-[9px] py-0.5 text-xs font-bold text-[var(--op-bad)]">{attention.length}</span>
                </div>
                {attention.map((t) => (
                  <button key={t.id} type="button" onClick={() => setSheetId(t.id)} className="flex cursor-pointer items-center gap-2.5 border-0 border-t border-[var(--op-chip)] bg-transparent py-2.5 text-left text-[var(--op-ink)]">
                    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                      <span className="text-[13px] font-medium break-all">{t.name}</span>
                      <span className="text-xs text-[var(--op-muted)]">{explain(t)?.short}</span>
                    </span>
                    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted-2)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m9 6 6 6-6 6" /></svg>
                  </button>
                ))}
              </section>
            )}
          </aside>
        )}
      </div>

      {sheet && <TemplateSheet template={sheet} onClose={() => setSheetId(null)} onDelete={onDelete} />}
    </div>
  );
}

function Stat({ label, value, chip, note, aria, onGo, bad = false }: { label: string; value: React.ReactNode; chip: string; note: string; aria: string; onGo: () => void; bad?: boolean }) {
  return (
    <div className={`flex flex-col gap-3 rounded-[22px] border bg-[var(--op-card)] px-5 pt-5 pb-[18px] ${bad ? "border-[var(--op-bad-line)]" : "border-[var(--op-line)]"}`}>
      <div className="flex items-center justify-between">
        <span className="text-base font-semibold">{label}</span>
        <button type="button" onClick={onGo} aria-label={aria} className="flex size-9 cursor-pointer items-center justify-center rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)]">
          <Arrow />
        </button>
      </div>
      <div className={`op-display text-[50px] leading-none font-semibold tracking-[-0.04em] ${bad ? "text-[var(--op-bad)]" : ""}`}>{value}</div>
      <div className={`flex items-center gap-2 text-[13px] ${bad ? "text-[var(--op-bad)]" : "text-[var(--op-rust)]"}`}>
        <span className={`rounded-md border px-[5px] py-px text-[11px] font-bold ${bad ? "border-[var(--op-bad-line)]" : "border-[var(--op-peach-line)]"}`}>{chip}</span>
        {note}
      </div>
    </div>
  );
}

function SelectedCard({ t, onMore }: { t: Template; onMore: () => void }) {
  const problem = explain(t);
  const quality = t.quality_score ? QUALITY[t.quality_score] : undefined;
  const wait = GROUPS.review.match(t.status)
    ? `${t.status === "IN_APPEAL" ? "Meta is re-checking it after an appeal. " : "Meta is reviewing it. "}Submitted ${ago(lastChanged(t))}. Usually takes about 20 minutes.`
    : t.status === "APPROVED" && !quality
      ? "Approved and ready to send."
      : "";

  return (
    <section className={`${card} flex flex-col gap-3.5 px-5 py-[18px]`}>
      <div className="flex items-center gap-3">
        <TemplateTile t={t} size={44} />
        <div className="min-w-0 flex-1">
          <h2 className="m-0 truncate text-base font-semibold" title={t.name}>{t.name}</h2>
          <div className="mt-0.5 text-xs text-[var(--op-muted)]">{metaLine(t, true)}</div>
        </div>
        <StatusChip status={t.status} />
      </div>

      <TemplatePreview components={t.components} clamp inbox />

      {problem && (
        <div className="flex gap-2 rounded-[14px] border border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] px-3.5 py-3 text-xs leading-normal text-[var(--op-ink-2)]">
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-bad)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mt-0.5 flex-none"><path d={ALERT_ICON} /></svg>
          <span><b className="font-semibold">{problem.title}.</b> {problem.plain}</span>
        </div>
      )}

      {quality && (
        <span className="flex items-center gap-[5px] text-xs text-[var(--op-muted)]">
          <span className="size-[7px] rounded-full" style={{ background: quality.dot }} />
          {quality.label}
        </span>
      )}
      {wait && <span className="text-xs text-[var(--op-muted)]">{wait}</span>}

      <div className="flex flex-wrap gap-2">
        {canUse(t) && (
          <Link to="/dashboard/broadcasts/new" className="flex min-h-11 flex-[1_1_140px] items-center justify-center gap-2 rounded-full bg-[#C2410C] text-sm font-semibold text-white no-underline">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d={SEND_ICON} /></svg>
            Use in campaign
          </Link>
        )}
        {canFix(t) && (
          <Link to="/dashboard/templates/$id/edit" params={{ id: String(t.id) }} className="flex min-h-11 flex-[1_1_140px] items-center justify-center rounded-full bg-[var(--op-solid)] text-sm font-semibold text-white no-underline">
            {fixLabel(t)}
          </Link>
        )}
        <button type="button" onClick={onMore} className="flex min-h-11 flex-[1_1_110px] cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--op-peach-2)] text-sm font-semibold text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]">
          Details
        </button>
      </div>
    </section>
  );
}
