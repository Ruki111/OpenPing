import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { TEMPLATES_CHANGED } from "@/lib/inbox-live";
import { PageHeader, PlusDisc, card, outlineBtn, primaryBtn } from "@/components/op";
import {
  TEMPLATE_TYPE_LABELS,
  TemplateType,
} from "@/stores/template-builder";

export const Route = createFileRoute("/dashboard/templates/")({
  component: TemplatesPage,
});

type Template = {
  id: number;
  channel: string;
  name: string;
  category: string;
  language: string;
  status: string;
  rejected_reason: string | null;
  quality_score: string | null;
  meta_template_id: string | null;
  components: ({ type?: TemplateType } & NonNullable<Components>) | null;
};

// Only these Meta states permit edits.
const EDITABLE = new Set(["APPROVED", "REJECTED", "PAUSED", "DRAFT"]);

const QUALITY_DOT: Record<string, string> = {
  GREEN: "bg-[#22A04B]",
  YELLOW: "bg-[#E8A317]",
  RED: "bg-[#C0262D]",
};

const STATUS_STYLES: Record<string, string> = {
  APPROVED: "border-[var(--op-ok-line)] bg-[var(--op-ok-bg)] text-[var(--op-ok)]",
  PENDING: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  IN_APPEAL: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  REJECTED: "border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] text-[var(--op-bad)]",
  DISABLED: "border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] text-[var(--op-bad)]",
  PAUSED: "border-[var(--op-peach-line)] bg-[var(--op-peach-2)] text-[var(--op-rust)]",
  DELETED: "border-transparent bg-[var(--op-chip)] text-[var(--op-muted)]",
  PENDING_DELETION: "border-transparent bg-[var(--op-chip)] text-[var(--op-muted)]",
};

const GROUPS = {
  all: { label: "All", match: () => true },
  approved: { label: "Approved", match: (s: string) => s === "APPROVED" },
  review: { label: "In review", match: (s: string) => s === "PENDING" || s === "IN_APPEAL" },
  attention: { label: "Needs attention", match: (s: string) => ["REJECTED", "PAUSED", "DISABLED"].includes(s) },
} as const;
type Group = keyof typeof GROUPS;

const chip = (on: boolean) =>
  `flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-[13px] font-semibold ${on ? "border-[var(--op-ink)] bg-[var(--op-solid)] text-white" : "border-[var(--op-line)] bg-[var(--op-card)] text-[var(--op-ink)]"}`;

function TemplatesPage() {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [group, setGroup] = useState<Group>("all");
  const [category, setCategory] = useState("ALL");
  const [query, setQuery] = useState("");

  // Refreshes after a delete or sync keep the current cards on screen until the new list lands.
  useEffect(() => {
    fetch(`${API}/templates?limit=200`, { credentials: "include" })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(formatError(d.detail, "Could not load templates"));
        setTemplates(d.templates ?? []);
        setLoadError("");
      })
      .catch((e) => {
        setTemplates([]);
        setLoadError(e instanceof Error ? e.message : "Could not load templates");
      })
      .finally(() => setLoading(false));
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

  async function onDelete(id: number) {
    try {
      const res = await fetch(`${API}/templates/${id}`, {
        method: "DELETE",
        credentials: "include",
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        toast.error(formatError(d.detail, "Could not delete template"));
        return;
      }
      toast.success("Template deleted");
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
      const res = await fetch(`${API}/templates/sync`, {
        method: "POST",
        credentials: "include",
      });
      const data = await res.json().catch(() => ({}));

      if (!res.ok) {
        // Preserve the current list if Meta sync fails.
        toast.error(formatError(data.detail, "Could not sync with Meta"));
        return;
      }

      const updated = data.updated?.length ?? 0;
      const imported = data.imported?.length ?? 0;
      if (quiet && !updated && !imported) return;
      toast.success(
        updated || imported
          ? `${updated} updated, ${imported} imported`
          : "Everything is already up to date",
      );
      setRefreshKey((k) => k + 1);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setSyncing(false);
    }
  }

  const pendingCount = templates.filter((t) => t.status === "PENDING").length;
  const q = query.trim().toLowerCase();
  const shown = templates.filter((t) => GROUPS[group].match(t.status) && (category === "ALL" || t.category === category) && (!q || t.name.includes(q)));
  const categories = [...new Set(templates.map((t) => t.category))].sort();
  const n = (g: Group) => (loading ? "–" : templates.filter((t) => GROUPS[g].match(t.status)).length.toLocaleString());

  async function confirmDelete(t: Template) {
    if (window.confirm(`Delete "${t.name}"? It is removed from Meta too, and campaigns can no longer use it. This cannot be undone.`)) await onDelete(t.id);
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader
        title="Templates"
        subtitle={`Message templates for WhatsApp, Instagram, and Facebook.${pendingCount > 0 ? ` ${pendingCount} awaiting Meta review.` : ""}`}
      >
        <Link to="/dashboard/templates/new" className={primaryBtn}>
          <PlusDisc />
          New template
        </Link>
        <button type="button" className={outlineBtn} onClick={() => onSync()} disabled={syncing}>
          {syncing ? "Syncing…" : "Sync status"}
        </button>
      </PageHeader>

      <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-2 rounded-[22px] px-5 py-[18px]">
          <span className="text-[15px] font-semibold">Templates</span>
          <span className="op-display text-[40px] leading-none font-semibold tracking-[-0.04em]">{n("all")}</span>
          <span className="text-[13px] text-[var(--op-peach)]">Synced with Meta</span>
        </div>
        {([
          ["approved", "Ready to send"],
          ["review", "Waiting on Meta"],
          ["attention", "Rejected, paused or disabled"],
        ] as [Group, string][]).map(([g, note]) => (
          <div key={g} className={`${card} flex flex-col gap-2 px-5 py-[18px]`}>
            <span className="text-[15px] font-semibold">{GROUPS[g].label}</span>
            <span className={`op-display text-[40px] leading-none font-semibold tracking-[-0.04em] ${g === "attention" && n(g) !== "0" && n(g) !== "–" ? "text-[var(--op-bad)]" : ""}`}>{n(g)}</span>
            <span className="text-[13px] text-[var(--op-rust)]">{note}</span>
          </div>
        ))}
      </section>

      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap gap-1.5">
          <div role="group" aria-label="Filter by status" className="flex flex-wrap gap-1.5">
            {(Object.keys(GROUPS) as Group[]).map((g) => (
              <button key={g} type="button" aria-pressed={group === g} onClick={() => setGroup(g)} className={chip(group === g)}>
                {GROUPS[g].label}
                <span className="text-[11px] opacity-70">{templates.filter((t) => GROUPS[g].match(t.status)).length}</span>
              </button>
            ))}
          </div>
          {categories.length > 1 && (
            <div role="group" aria-label="Filter by category" className="flex flex-wrap gap-1.5">
              {["ALL", ...categories].map((c) => (
                <button key={c} type="button" aria-pressed={category === c} onClick={() => setCategory(c)} className={chip(category === c)}>
                  {c === "ALL" ? "Any category" : c.charAt(0) + c.slice(1).toLowerCase()}
                </button>
              ))}
            </div>
          )}
        </div>
        <label className="flex min-h-9 w-full max-w-[260px] items-center gap-2 rounded-full bg-[var(--op-field)] px-3 shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]">
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
          <span className="sr-only">Search templates</span>
          <input type="search" placeholder="Search by name" value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] outline-none" />
        </label>
      </div>

      {shown.length ? (
        <section aria-label="Templates" className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-3.5">
          {shown.map((t) => (
            <article key={t.id} className={`${card} flex flex-col gap-3 p-[18px]`}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="m-0 truncate font-mono text-[14px] font-semibold" title={t.name}>{t.name}</h2>
                  <div className="mt-1 flex flex-wrap items-center gap-x-1.5 text-xs text-[var(--op-muted)]">
                    <span>{t.category.charAt(0) + t.category.slice(1).toLowerCase()}</span>·<span>{t.language}</span>·<span>{TEMPLATE_TYPE_LABELS[t.components?.type ?? "STANDARD"]}</span>
                    {t.channel !== "whatsapp" && <>·<span>{t.channel}</span></>}
                  </div>
                </div>
                <span className={`flex-none rounded-md border px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${STATUS_STYLES[t.status] ?? "border-transparent bg-[var(--op-chip)] text-[var(--op-ink-2)]"}`}>{t.status.replace(/_/g, " ")}</span>
              </div>

              <Preview c={t.components} />

              {t.rejected_reason && <p className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-xs text-[var(--op-bad)]">{t.rejected_reason}</p>}

              <div className="mt-auto flex flex-wrap items-center gap-2 pt-1">
                {t.quality_score && t.quality_score !== "UNKNOWN" && (
                  <span className="flex items-center gap-1.5 text-xs text-[var(--op-muted)]" title="Meta's quality rating for this template">
                    <span className={`size-2 rounded-full ${QUALITY_DOT[t.quality_score] ?? "bg-[var(--op-line-3)]"}`} />
                    Quality {t.quality_score.toLowerCase()}
                  </span>
                )}
                <span className="flex-1" />
                {t.status === "APPROVED" && t.channel === "whatsapp" && (
                  <Link to="/dashboard/broadcasts/new" className="flex min-h-8 items-center rounded-full bg-[var(--op-solid)] px-3 text-xs font-semibold text-white no-underline">Use in campaign</Link>
                )}
                {EDITABLE.has(t.status) && (
                  <Link to="/dashboard/templates/$id/edit" params={{ id: String(t.id) }} className="flex min-h-8 items-center rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-xs font-semibold text-[var(--op-ink)] no-underline">Edit</Link>
                )}
                <button type="button" onClick={() => confirmDelete(t)} aria-label={`Delete ${t.name}`} className="flex size-8 cursor-pointer items-center justify-center rounded-full border border-[var(--op-bad-line)] bg-[var(--op-bad-bg)]">
                  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-bad)" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5" /></svg>
                </button>
              </div>
            </article>
          ))}
        </section>
      ) : (
        <div className={`${card} flex flex-col items-center gap-3 px-6 py-14 text-center text-[var(--op-muted)]`}>
          {loading ? (
            "Loading…"
          ) : loadError ? (
            <span className="text-destructive">{loadError}</span>
          ) : templates.length ? (
            "No templates match these filters."
          ) : (
            <>
              No templates yet. Create one, or sync to import those already in your Meta account.
              <Link to="/dashboard/templates/new" className={`${primaryBtn} min-h-10 pl-[22px] text-[13px]`}>Create a template</Link>
            </>
          )}
        </div>
      )}
    </div>
  );
}

type Components = {
  header?: { format?: string | null; text?: string | null } | null;
  body?: { text?: string | null } | null;
  footer?: { text?: string | null } | null;
  buttons?: { type?: string; text?: string }[] | null;
} | null;

const BUTTON_LABELS: Record<string, string> = { COPY_CODE: "Copy code", OTP: "Copy code", FLOW: "Open form", CATALOG: "View catalog", MPM: "View items" };

// {{1}} / {{name}} placeholders as chips, so the parts filled at send time stand out.
function marks(text: string) {
  return text.split(/(\{\{\s*[\w.]+\s*\}\})/).map((part, i) =>
    /^\{\{/.test(part) ? <span key={i} className="rounded bg-[var(--op-peach)] px-1 font-mono text-[11px] text-[var(--op-rust)]">{part}</span> : part,
  );
}

// A WhatsApp-style bubble of the stored template, so you can tell templates apart at a glance.
function Preview({ c }: { c: Components }) {
  const header = c?.header;
  return (
    <div className="rounded-2xl bg-[var(--op-sand)] p-2.5">
      <div className="overflow-hidden rounded-[14px_14px_14px_4px] bg-[var(--op-card)] text-[13px] leading-[1.45] text-[var(--op-ink-2)] shadow-[0_1px_1px_rgba(20,20,20,0.06)]">
        {header?.format && header.format !== "TEXT" && (
          <div className="op-soon flex h-16 items-center justify-center text-[11px] font-semibold tracking-wide text-[var(--op-rust)] uppercase">{header.format.toLowerCase()} header</div>
        )}
        <div className="px-3 py-2.5">
          {header?.format === "TEXT" && header.text && <b className="mb-1 block font-semibold text-[var(--op-ink)]">{marks(header.text)}</b>}
          <p className="m-0 line-clamp-5 break-words whitespace-pre-wrap">{c?.body?.text ? marks(c.body.text) : <span className="text-[var(--op-muted-2)]">No body text</span>}</p>
          {c?.footer?.text && <p className="m-0 mt-1.5 text-[11px] text-[var(--op-muted-2)]">{c.footer.text}</p>}
        </div>
        {!!c?.buttons?.length && (
          <div className="flex flex-col border-t border-[var(--op-line-2)]">
            {c.buttons.slice(0, 3).map((b, i) => (
              <span key={i} className="border-b border-[var(--op-line-2)] py-1.5 text-center text-[12px] font-semibold text-[#C2410C] last:border-b-0">{b.text || BUTTON_LABELS[b.type ?? ""] || "Button"}</span>
            ))}
            {c.buttons.length > 3 && <span className="py-1 text-center text-[11px] text-[var(--op-muted-2)]">+{c.buttons.length - 3} more</span>}
          </div>
        )}
      </div>
    </div>
  );
}
