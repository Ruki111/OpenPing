import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { BackHeader, BackIcon, backBtn } from "@/components/op";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { TemplateForm } from "./-template-form";
import { StoredTemplate, useTemplateBuilder } from "@/stores/template-builder";

export const Route = createFileRoute("/dashboard/templates/$id/edit")({
  component: EditTemplatePage,
});

function EditTemplatePage() {
  const navigate = useNavigate();
  const { id } = Route.useParams();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const { buildPayload, hydrate, name } = useTemplateBuilder();

  useEffect(() => {
    // Templates have no detail GET endpoint; read this template from the list.
    fetch(`${API}/templates?limit=200`, { credentials: "include" })
      .then(async (r) => {
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(formatError(data.detail, "Could not load template"));
        const template = (data.templates ?? []).find(
          (t: { id: number }) => String(t.id) === id,
        ) as StoredTemplate | undefined;
        if (!template) throw new Error("Template not found");
        hydrate(template);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load template"))
      .finally(() => setLoading(false));
  }, [id, hydrate]);

  async function onSave() {
    setError("");
    setSaving(true);
    try {
      const res = await fetch(`${API}/templates/${id}`, {
        method: "PUT",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildPayload()),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save template"));
        return;
      }
      navigate({ to: "/dashboard/templates" });
    } catch {
      setError("Could not reach the server");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <BackHeader
        back={<Link to="/dashboard/templates" aria-label="Back to templates" className={backBtn}><BackIcon /></Link>}
        title="Edit template"
        subtitle={name ? <><span className="font-mono text-[14px] text-[var(--op-ink)]">{name}</span> · Meta replaces every component on an edit, so the whole template is sent again.</> : "Meta replaces every component on an edit, so the whole template is sent again."}
      />
      {loading ? (
        <p className="m-0 text-sm text-[var(--op-muted)]">Loading…</p>
      ) : (
            <TemplateForm
              submitLabel="Resubmit for review"
              saving={saving}
              error={error}
              lockIdentity
              notice="Editing sends the template back into review. The approved version keeps sending until Meta finishes reviewing this one. Meta allows 10 edits per 30 days, or 1 per 24 hours, on an approved template."
              onSubmit={onSave}
            />
      )}
    </div>
  );
}
