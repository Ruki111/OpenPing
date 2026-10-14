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

  // The builder store is global, so a previous edit would otherwise still be
  // sitting in the form.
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
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader>
          <CardTitle>New template</CardTitle>
          <CardDescription>
            Pick a channel, then build the template with no code.
          </CardDescription>
        </CardHeader>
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
