import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PageHeader, PlusDisc, card, outlineBtn, primaryBtn } from "@/components/op";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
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
  components: { type?: TemplateType } | null;
};

// Only these Meta states permit edits.
const EDITABLE = new Set(["APPROVED", "REJECTED", "PAUSED", "DRAFT"]);

const QUALITY_STYLES: Record<string, string> = {
  GREEN: "border-transparent bg-emerald-100 text-emerald-800",
  YELLOW: "border-transparent bg-amber-100 text-amber-800",
  RED: "border-transparent bg-red-100 text-red-800",
};

const STATUS_STYLES: Record<string, string> = {
  APPROVED: "border-transparent bg-emerald-100 text-emerald-800",
  PENDING: "border-transparent bg-amber-100 text-amber-800",
  IN_APPEAL: "border-transparent bg-amber-100 text-amber-800",
  REJECTED: "border-transparent bg-red-100 text-red-800",
  DISABLED: "border-transparent bg-red-100 text-red-800",
  PAUSED: "border-transparent bg-orange-100 text-orange-800",
  DELETED: "border-transparent bg-zinc-200 text-zinc-700",
  PENDING_DELETION: "border-transparent bg-zinc-200 text-zinc-700",
};

function StatusBadge({ status, reason }: { status: string; reason: string | null }) {
  return (
    <span className="flex flex-col gap-0.5">
      <Badge variant="outline" className={STATUS_STYLES[status] ?? ""}>
        {status.replace(/_/g, " ")}
      </Badge>
      {reason ? (
        <span className="text-xs text-muted-foreground">{reason}</span>
      ) : null}
    </span>
  );
}

function TemplatesPage() {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    setLoading(true);
    setLoadError("");
    fetch(`${API}/templates?limit=100`, { credentials: "include" })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(formatError(d.detail, "Could not load templates"));
        setTemplates(d.templates ?? []);
      })
      .catch((e) => {
        setTemplates([]);
        setLoadError(e instanceof Error ? e.message : "Could not load templates");
      })
      .finally(() => setLoading(false));
  }, [refreshKey]);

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
  async function onSync() {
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
        <button type="button" className={outlineBtn} onClick={onSync} disabled={syncing}>
          {syncing ? "Syncing…" : "Sync status"}
        </button>
      </PageHeader>
      <section className={`${card} overflow-x-auto px-2 py-1`}>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Category</TableHead>
                  <TableHead>Language</TableHead>
                  <TableHead>Quality</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {templates.length ? (
                  templates.map((t) => (
                    <TableRow key={t.id}>
                      <TableCell className="font-mono">{t.name}</TableCell>
                      <TableCell>
                        <StatusBadge
                          status={t.status}
                          reason={t.rejected_reason}
                        />
                      </TableCell>
                      <TableCell>
                        {TEMPLATE_TYPE_LABELS[t.components?.type ?? "STANDARD"]}
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline">{t.category}</Badge>
                      </TableCell>
                      <TableCell>{t.language}</TableCell>
                      <TableCell>
                        {t.quality_score && t.quality_score !== "UNKNOWN" ? (
                          <Badge
                            variant="outline"
                            className={QUALITY_STYLES[t.quality_score] ?? ""}
                          >
                            {t.quality_score}
                          </Badge>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </TableCell>
                      <TableCell className="flex gap-1">
                        {EDITABLE.has(t.status) ? (
                          <Button variant="ghost" size="sm" asChild>
                            <Link to="/dashboard/templates/$id/edit" params={{ id: String(t.id) }}>
                              Edit
                            </Link>
                          </Button>
                        ) : null}
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => onDelete(t.id)}
                        >
                          Delete
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))
                ) : (
                  <TableRow>
                    <TableCell
                      colSpan={7}
                      className="h-24 text-center text-muted-foreground"
                    >
                      {loading ? (
                        "Loading…"
                      ) : loadError ? (
                        <span className="text-destructive">{loadError}</span>
                      ) : (
                        "No templates yet."
                      )}
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
      </section>
    </div>
  );
}
