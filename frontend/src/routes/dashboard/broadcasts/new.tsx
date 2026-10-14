import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

export const Route = createFileRoute("/dashboard/broadcasts/new")({
  component: NewBroadcastPage,
});

// Everything the form has to collect comes from the API, not from parsing
// {{...}} again here: the placeholder rules already live in the backend and a
// second copy in TypeScript would drift the first time Meta changes one.
type RequiredVariables = {
  parameter_format: "POSITIONAL" | "NAMED";
  header: { format: string | null; tokens: string[]; media: boolean };
  body: { tokens: string[] };
  buttons: { index: number; type: string; label: string; url?: string; default?: string }[];
  contact_fields: string[];
};

type SendableTemplate = {
  id: number;
  name: string;
  category: string;
  language: string;
  type: string;
  sendable: boolean;
  reason: string | null;
  components: { body?: { text?: string }; header?: { text?: string; format?: string } } | null;
  variables: RequiredVariables;
};

type Contact = {
  id: number;
  name: string;
  phone: { country_code: string; number: string };
};

const CUSTOM = "__custom__"; // Radix Select has no empty-string value.

const CONTACT_FIELD_LABELS: Record<string, string> = {
  name: "Contact name",
  phone: "Contact phone",
  instagram_username: "Instagram username",
  facebook_user_id: "Facebook user ID",
};

/**
 * One variable: either a literal every recipient gets, or a contact field
 * resolved per recipient. The stored value is the whole distinction —
 * "contact.name" is a reference, anything else is text.
 */
function VariableInput({
  label,
  hint,
  value,
  fields,
  onChange,
}: {
  label: string;
  hint?: string;
  value: string;
  fields: string[];
  onChange: (next: string) => void;
}) {
  const isReference = value.startsWith("contact.");
  return (
    <div className="grid gap-1.5">
      <Label className="font-mono text-xs">{label}</Label>
      <div className="flex gap-2">
        <Select
          value={isReference ? value : CUSTOM}
          onValueChange={(next) => onChange(next === CUSTOM ? "" : next)}
        >
          <SelectTrigger className="w-52">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={CUSTOM}>Same text for everyone</SelectItem>
            {fields.map((field) => (
              <SelectItem key={field} value={`contact.${field}`}>
                {CONTACT_FIELD_LABELS[field] ?? field}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {isReference ? (
          <div className="flex flex-1 items-center text-sm text-muted-foreground">
            Filled in per recipient.
          </div>
        ) : (
          <Input
            className="flex-1"
            value={value}
            placeholder="Value"
            onChange={(e) => onChange(e.target.value)}
          />
        )}
      </div>
      {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

function NewBroadcastPage() {
  const navigate = useNavigate();

  const [templates, setTemplates] = useState<SendableTemplate[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [name, setName] = useState("");
  const [loadError, setLoadError] = useState("");
  const [sending, setSending] = useState(false);

  const [header, setHeader] = useState<Record<string, string>>({});
  const [body, setBody] = useState<Record<string, string>>({});
  const [buttons, setButtons] = useState<Record<string, string>>({});

  const [audience, setAudience] = useState<"all" | "selected">("all");
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [contactTotal, setContactTotal] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [search, setSearch] = useState("");

  useEffect(() => {
    fetch(`${API}/broadcasts/templates`, { credentials: "include" })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(formatError(d.detail, "Could not load templates"));
        setTemplates(d.templates ?? []);
      })
      .catch((e) =>
        setLoadError(e instanceof Error ? e.message : "Could not load templates"),
      );
  }, []);

  // Contacts load whichever audience is picked: the count is what tells you
  // how many messages "everyone" actually means before you send them.
  useEffect(() => {
    const params = new URLSearchParams({ limit: "200" });
    if (search) params.set("q", search);
    fetch(`${API}/contacts?${params}`, { credentials: "include" })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok) return;
        setContacts(d.contacts ?? []);
        if (!search) setContactTotal(d.total ?? 0);
      })
      .catch(() => undefined);
  }, [search]);

  const template = useMemo(
    () => templates.find((t) => String(t.id) === templateId) ?? null,
    [templates, templateId],
  );

  function pickTemplate(next: string) {
    setTemplateId(next);
    // Variables belong to the template that declared them; carrying values
    // across a switch produces a mapping for tokens that no longer exist.
    setHeader({});
    setBody({});
    const picked = templates.find((t) => String(t.id) === next);
    setButtons(
      Object.fromEntries(
        (picked?.variables.buttons ?? [])
          .filter((b) => b.default)
          .map((b) => [String(b.index), b.default as string]),
      ),
    );
  }

  const required = template?.variables;
  const recipientCount = audience === "all" ? contactTotal : selected.size;

  const missing: string[] = [];
  if (required) {
    for (const token of required.header.tokens)
      if (!header[token]?.trim()) missing.push(`header {{${token}}}`);
    if (required.header.media && !header.media?.trim())
      missing.push(`${(required.header.format ?? "media").toLowerCase()} header`);
    for (const token of required.body.tokens)
      if (!body[token]?.trim()) missing.push(`body {{${token}}}`);
    for (const button of required.buttons)
      if (!buttons[String(button.index)]?.trim()) missing.push(button.label || "button value");
  }

  const blocked =
    !template || !template.sendable || !name.trim() || !recipientCount || missing.length > 0;

  async function onSend() {
    if (!template) return;
    setSending(true);
    try {
      const res = await fetch(`${API}/broadcasts`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.trim(),
          template_id: template.id,
          audience,
          contact_ids: audience === "selected" ? [...selected] : [],
          variables: { header, body, buttons },
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        toast.error(formatError(data.detail, "Could not start the broadcast"));
        return;
      }
      toast.success(data.message ?? "Broadcast queued");
      navigate({
        to: "/dashboard/broadcasts/$id",
        params: { id: String(data.broadcast.id) },
      });
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader>
          <CardTitle>New broadcast</CardTitle>
          <CardDescription>
            WhatsApp only accepts a pre-approved template outside the 24-hour
            customer service window, so a broadcast is always a template send.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-6">
          {loadError ? <p className="text-sm text-destructive">{loadError}</p> : null}

          <div className="grid gap-1.5">
            <Label htmlFor="broadcast-name">Name</Label>
            <Input
              id="broadcast-name"
              value={name}
              placeholder="Diwali sale — existing customers"
              onChange={(e) => setName(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              For your records only. Recipients never see it.
            </p>
          </div>

          <div className="grid gap-1.5">
            <Label>Template</Label>
            <Select value={templateId} onValueChange={pickTemplate}>
              <SelectTrigger>
                <SelectValue placeholder="Pick an approved template" />
              </SelectTrigger>
              <SelectContent>
                {templates.length ? (
                  templates.map((t) => (
                    <SelectItem key={t.id} value={String(t.id)} disabled={!t.sendable}>
                      {t.name} · {t.category} · {t.language}
                    </SelectItem>
                  ))
                ) : (
                  <SelectItem value="__none__" disabled>
                    No approved templates yet
                  </SelectItem>
                )}
              </SelectContent>
            </Select>
            {template && !template.sendable ? (
              <p className="text-xs text-destructive">{template.reason}</p>
            ) : null}
            {!templates.length && !loadError ? (
              <p className="text-xs text-muted-foreground">
                Only approved templates can be sent.{" "}
                <Link className="underline" to="/dashboard/templates">
                  Check template status
                </Link>
                .
              </p>
            ) : null}
          </div>

          {template?.components?.body?.text ? (
            <div className="grid gap-1.5">
              <Label>Message</Label>
              <pre className="whitespace-pre-wrap rounded border bg-muted/40 p-3 text-sm">
                {template.components.body.text}
              </pre>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {required &&
      (required.header.tokens.length ||
        required.header.media ||
        required.body.tokens.length ||
        required.buttons.length) ? (
        <Card>
          <CardHeader>
            <CardTitle>Values</CardTitle>
            <CardDescription>
              {required.parameter_format === "NAMED"
                ? "This template uses named variables."
                : "This template uses numbered variables."}{" "}
              Pick a contact field to personalise per recipient, or type one
              value for everyone.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4">
            {required.header.media ? (
              <div className="grid gap-1.5">
                <Label htmlFor="header-media">
                  {required.header.format} header
                </Label>
                <Input
                  id="header-media"
                  value={header.media ?? ""}
                  placeholder="https://example.com/banner.jpg"
                  onChange={(e) =>
                    setHeader((h) => ({ ...h, media: e.target.value }))
                  }
                />
                <p className="text-xs text-muted-foreground">
                  A public HTTPS link. Meta fetches the asset at send time — the
                  handle used when the template was created is only a sample.
                </p>
              </div>
            ) : null}

            {required.header.tokens.map((token) => (
              <VariableInput
                key={`h-${token}`}
                label={`Header {{${token}}}`}
                value={header[token] ?? ""}
                fields={required.contact_fields}
                onChange={(next) => setHeader((h) => ({ ...h, [token]: next }))}
              />
            ))}

            {required.body.tokens.map((token) => (
              <VariableInput
                key={`b-${token}`}
                label={`Body {{${token}}}`}
                value={body[token] ?? ""}
                fields={required.contact_fields}
                onChange={(next) => setBody((b) => ({ ...b, [token]: next }))}
              />
            ))}

            {required.buttons.map((button) => (
              <VariableInput
                key={`btn-${button.index}`}
                label={button.label || `Button ${button.index + 1}`}
                hint={
                  button.type === "URL"
                    ? `Appended to ${button.url?.replace(/\{\{.*\}\}$/, "")}`
                    : "The coupon code the button copies."
                }
                value={buttons[String(button.index)] ?? ""}
                fields={required.contact_fields}
                onChange={(next) =>
                  setButtons((b) => ({ ...b, [String(button.index)]: next }))
                }
              />
            ))}
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Recipients</CardTitle>
          <CardDescription>
            Duplicate numbers are sent to once. Meta caps how many marketing
            messages a person receives per day across all businesses, so some
            may come back undelivered.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <Select
            value={audience}
            onValueChange={(v) => setAudience(v as "all" | "selected")}
          >
            <SelectTrigger className="w-72">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">
                Everyone in my contacts ({contactTotal})
              </SelectItem>
              <SelectItem value="selected">Pick contacts</SelectItem>
            </SelectContent>
          </Select>

          {audience === "selected" ? (
            <>
              <Input
                value={search}
                placeholder="Search contacts"
                onChange={(e) => setSearch(e.target.value)}
              />
              <div className="max-h-72 overflow-y-auto rounded border">
                {contacts.length ? (
                  contacts.map((c) => (
                    <label
                      key={c.id}
                      className="flex cursor-pointer items-center gap-3 border-b px-3 py-2 text-sm last:border-b-0 hover:bg-muted/50"
                    >
                      <Checkbox
                        checked={selected.has(c.id)}
                        onCheckedChange={(checked) =>
                          setSelected((prev) => {
                            const next = new Set(prev);
                            if (checked) next.add(c.id);
                            else next.delete(c.id);
                            return next;
                          })
                        }
                      />
                      <span className="flex-1">{c.name}</span>
                      <span className="font-mono text-xs text-muted-foreground">
                        +{c.phone?.country_code} {c.phone?.number}
                      </span>
                    </label>
                  ))
                ) : (
                  <p className="p-4 text-sm text-muted-foreground">
                    No contacts match.
                  </p>
                )}
              </div>
              <p className="text-xs text-muted-foreground">
                {selected.size} selected. Showing the first 200 — search to
                narrow, or choose &ldquo;Everyone&rdquo;.
              </p>
            </>
          ) : null}
        </CardContent>
      </Card>

      <div className="flex items-center justify-between gap-4">
        <div className="text-sm text-muted-foreground">
          {missing.length ? (
            <span className="text-destructive">
              Fill in: {missing.join(", ")}
            </span>
          ) : template && recipientCount ? (
            <>
              Sending{" "}
              <Badge variant="outline" className="font-mono">
                {template.name}
              </Badge>{" "}
              to {recipientCount} contact{recipientCount === 1 ? "" : "s"}.
            </>
          ) : (
            "Pick a template and some recipients."
          )}
        </div>
        <div className="flex gap-2">
          <Button variant="outline" asChild>
            <Link to="/dashboard/broadcasts">Cancel</Link>
          </Button>
          <Button onClick={onSend} disabled={blocked || sending}>
            {sending ? "Starting…" : `Send to ${recipientCount}`}
          </Button>
        </div>
      </div>
    </div>
  );
}
