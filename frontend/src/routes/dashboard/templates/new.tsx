import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { BackHeader, BackIcon, backBtn } from "@/components/op";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Card, CardContent } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { TemplateForm } from "./-template-form";
import { useTemplateBuilder } from "@/stores/template-builder";

export const Route = createFileRoute("/dashboard/templates/new")({
  component: NewTemplatePage,
});

type Channel = "whatsapp" | "instagram" | "facebook";

function NewTemplatePage() {
  const navigate = useNavigate();
  const [channel, setChannel] = useState<Channel>("whatsapp");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const { buildPayload, reset } = useTemplateBuilder();

  // Clear the global builder store so a previous edit cannot leak into a new template.
  useEffect(() => reset(), [reset]);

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
      <BackHeader
        back={<Link to="/dashboard/templates" aria-label="Back to templates" className={backBtn}><BackIcon /></Link>}
        title="New template"
        subtitle="Pick a channel, then build the template with no code. Meta reviews it before you can send it."
      />
      <Card>
        <CardContent className="flex flex-col gap-6">
          <div className="flex flex-col gap-2">
            <Label htmlFor="channel">Channel</Label>
            <Select value={channel} onValueChange={(v) => setChannel(v as Channel)}>
              <SelectTrigger id="channel" className="w-full sm:w-64">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="whatsapp">WhatsApp</SelectItem>
                <SelectItem value="facebook" disabled>
                  Facebook — coming soon
                </SelectItem>
                <SelectItem value="instagram" disabled>
                  Instagram — coming soon
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          {channel !== "whatsapp" ? (
            <p className="text-sm text-muted-foreground">
              Template building for this channel isn&apos;t available yet.
            </p>
          ) : (
            <TemplateForm
              submitLabel="Save template"
              saving={saving}
              error={error}
              onSubmit={onSave}
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
