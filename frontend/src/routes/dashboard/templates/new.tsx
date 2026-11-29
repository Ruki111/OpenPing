import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { allTemplates } from "@/lib/all-templates";
import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Skeleton } from "@/components/op";
import { useTemplateBuilder, cleanTemplateName } from "@/stores/template-builder";

import { STARTERS } from "./-starters";
import { TemplateForm } from "./-template-form";
import { canDuplicate, type Template } from "./-template-meta";

export const Route = createFileRoute("/dashboard/templates/new")({
  // A starter id from the templates list, or the id of a template to copy.
  validateSearch: (search: Record<string, unknown>): { starter?: string; from?: string } => ({
    starter: typeof search.starter === "string" ? search.starter : undefined,
    from: typeof search.from === "string" ? search.from : undefined,
  }),
  component: NewTemplatePage,
});

function NewTemplatePage() {
  const navigate = useNavigate();
  const { starter, from } = Route.useSearch();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [taken, setTaken] = useState<Set<string>>(new Set());
  // Tracks which ?from= id we finished loading (and any error). Derived loading avoids setState-in-effect.
  const [copy, setCopy] = useState<{ id: string; error?: string } | null>(null);
  const loadingFrom = !!from && copy?.id !== from;
  const fromError = from && copy?.id === from ? copy.error : undefined;

  const { buildPayload, hydrate, reset } = useTemplateBuilder();

  useEffect(() => {
    let cancelled = false;
    // Clear the global builder store so a previous edit cannot leak into a new template.
    reset();
    const head = !from ? STARTERS.find((s) => s.id === starter) : undefined;
    if (head) hydrate(head.template);

    // Templates have no detail GET endpoint; the list also tells us which names are taken.
    allTemplates<Template>()
      .then((list) => {
        if (cancelled) return;
        const used = new Set(list.map((t) => `${t.name}:${t.language}`));
        setTaken(used);
        // Only rename if the user hasn't already changed the starter name while the list loaded.
        if (head && useTemplateBuilder.getState().name === head.template.name) {
          let name = head.template.name;
          for (let n = 2; used.has(`${name}:${head.template.language}`); n++) name = `${head.template.name}_${n}`;
          useTemplateBuilder.getState().setName(name);
        }
        if (!from) return;
        const source = list.find((t) => String(t.id) === from);
        if (!source) throw new Error("Template not found");
        if (!canDuplicate(source)) {
          throw new Error("This template has parts OpenPing can't copy yet. Open it in WhatsApp Manager to change those parts.");
        }
        hydrate({ ...source, name: `${source.name}_copy` });
        setCopy({ id: from });
      })
      .catch((e) => {
        if (cancelled || !from) return;
        setCopy({ id: from, error: e instanceof Error ? e.message : "Could not load template" });
      });

    return () => {
      cancelled = true;
    };
  }, [reset, hydrate, starter, from]);

  async function onSave() {
    setError("");
    setSaving(true);
    try {
      const res = await fetch(`${API}/templates`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildPayload()),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save template"));
        return;
      }
      const name = cleanTemplateName(useTemplateBuilder.getState().name);
      toast.success(data.submitted_to_meta ? `Sent ${name} to Meta. It's now in review.` : `Saved ${name} as a draft. Connect WhatsApp to send it to Meta.`);
      reset();
      navigate({ to: "/dashboard/templates" });
    } catch {
      setError("Could not reach the server");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      {loadingFrom ? (
        <div role="status" aria-label="Loading" className="grid items-start gap-4 lg:grid-cols-[1fr_340px]">
          <div className="flex flex-col gap-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-40 rounded-[22px]" />)}</div>
          <Skeleton className="h-[420px] rounded-[22px]" />
        </div>
      ) : fromError ? (
        <p role="alert" className="m-0 text-sm text-[var(--op-bad)]">{fromError}</p>
      ) : (
        <TemplateForm
          title="New template"
          subtitle="Choose a type, name it and write your message. Then send it to Meta for approval."
          submitLabel="Create template"
          saving={saving}
          error={error}
          takenNames={taken}
          onSubmit={onSave}
        />
      )}
    </div>
  );
}
