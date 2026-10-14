import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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

  const { buildPayload, hydrate } = useTemplateBuilder();

  useEffect(() => {
    // No GET /templates/{id} exists; the list is the only read path, and it is
    // capped low enough that one extra page fetch is cheaper than a new route.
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
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader>
          <CardTitle>Edit template</CardTitle>
          <CardDescription>
            Meta replaces every component on an edit, so this form submits the
            whole template — not just what changed.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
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
        </CardContent>
      </Card>
    </div>
  );
}
