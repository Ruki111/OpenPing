import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Avatar, BackHeader, BackIcon, backBtn } from "@/components/op";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import type { PreviewValue, TemplateComponents } from "@/lib/template-preview";
import { TemplatePreview } from "@/components/template-preview";
import { ImportContacts } from "../contacts/-import-contacts";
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
  // ?contacts=1,2,3 comes from selecting people on the Contacts page.
  validateSearch: (search: Record<string, unknown>): { contacts?: string } => ({
    contacts: typeof search.contacts === "string" || typeof search.contacts === "number" ? String(search.contacts) : undefined,
  }),
  component: NewBroadcastPage,
});

// Use API-declared variables so placeholder rules stay in the backend.
type RequiredVariables = {
  parameter_format: "POSITIONAL" | "NAMED";
  header: { format: string | null; tokens: string[]; media: boolean; location: boolean };
  body: { tokens: string[] };
  buttons: { index: number; type: string; label: string; url?: string; default?: string }[];
  contact_fields: string[];
};

type SendableTemplate = {
  id: string;
  name: string;
  category: string;
  language: string;
  type: string;
  sendable: boolean;
  reason: string | null;
  components: TemplateComponents | null;
  variables: RequiredVariables;
};

type Upload = {
  id: string;
  file_name: string;
  status: string;
  contacts: number;
  rows_done: number;
  rows_total: number | null;
  columns: string[];
};

// Rolling 24-hour unique-recipient limit and current usage from GET /broadcasts/allowance.
type Allowance = {
  known: boolean;
  unlimited: boolean;
  limit: number | null;
  used: number;
  available: number | null;
};

type Contact = {
  id: string;
  name: string;
  phone: { country_code: string; number: string };
  opted_out: boolean;
};

// Advisory large-send warning; actual Meta limits vary by account.
const LARGE_SEND = 1000;

const CUSTOM = "__custom__"; // Radix Select has no empty-string value.

const CONTACT_FIELD_LABELS: Record<string, string> = {
  name: "Contact name",
  phone: "Contact phone",
  instagram_username: "Instagram username",
  facebook_user_id: "Facebook user ID",
};

/* contact.<field> resolves per recipient; all other values are shared literal text. */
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

type Values = { header: Record<string, string>; body: Record<string, string>; buttons: Record<string, string> };

// Shared text shows as typed; contact.<field> differs per recipient, so it shows as a labelled chip.
function forPreview(values: Record<string, string>): Record<string, PreviewValue> {
  return Object.fromEntries(
    Object.entries(values).map(([token, value]) => {
      if (!value.startsWith("contact.")) return [token, value];
      const field = value.slice("contact.".length);
      return [token, { label: CONTACT_FIELD_LABELS[field] ?? field }];
    }),
  );
}

const NO_REMINDER = "__none__";

// What still needs a value before this template can be sent.
function missingValues(required: RequiredVariables, { header, body, buttons }: Values): string[] {
  const missing: string[] = [];
  for (const token of required.header.tokens)
    if (!header[token]?.trim()) missing.push(`header {{${token}}}`);
  if (required.header.media && !header.media_id?.trim() && !header.media?.trim())
    missing.push(`${(required.header.format ?? "media").toLowerCase()} header`);
  for (const token of required.body.tokens)
    if (!body[token]?.trim()) missing.push(`body {{${token}}}`);
  for (const button of required.buttons)
    if (!buttons[String(button.index)]?.trim()) missing.push(button.label || "button value");
  if (required.header.location)
    for (const key of ["latitude", "longitude"])
      if (!header[key]?.trim() || Number.isNaN(Number(header[key])))
        missing.push(`location ${key}`);
  return missing;
}

// Mirrors the API's allowed upload types (broadcasts/controller.py _MEDIA_TYPES).
const MEDIA_ACCEPT: Record<string, string> = {
  IMAGE: "image/jpeg,image/png",
  VIDEO: "video/mp4,video/3gpp",
  DOCUMENT: "application/pdf",
};

function NewBroadcastPage() {
  const navigate = useNavigate();

  const [templates, setTemplates] = useState<SendableTemplate[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [name, setName] = useState("");
  const [loadError, setLoadError] = useState("");
  const [sending, setSending] = useState(false);

  const [header, setHeader] = useState<Record<string, string>>({});
  const [uploadingMedia, setUploadingMedia] = useState(false);
  const mediaUploadVersion = useRef(0);
  // Reuse one create key per page visit so double-clicks and lost-response retries cannot create
  // duplicate sends.
  const requestKey = useRef(`${Date.now()}-${Math.random().toString(36).slice(2)}`);
  const [body, setBody] = useState<Record<string, string>>({});
  const [buttons, setButtons] = useState<Record<string, string>>({});

  const { contacts: picked } = Route.useSearch();
  const pickedIds = (picked ?? "").split(",").filter((id) => /^[0-9a-f-]{36}$/i.test(id));
  const [audience, setAudience] = useState<"upload" | "selected">(pickedIds.length ? "selected" : "upload");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [allowance, setAllowance] = useState<Allowance | null>(null);
  const [uploadId, setUploadId] = useState("");
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [selected, setSelected] = useState<Set<string>>(() => new Set(pickedIds));
  const [search, setSearch] = useState("");

  const [scheduleAt, setScheduleAt] = useState(""); // datetime-local, local time
  const [consent, setConsent] = useState(false);
  // More contacts than Meta's daily limit has room for: wait for room, or send what fits and skip the rest.
  const [onLimit, setOnLimit] = useState<"wait" | "skip">("wait");
  // Marketing only: Meta holds some messages back (131049) and says to try again a day later.
  const [retryHeldBack, setRetryHeldBack] = useState(false);
  const [reminderId, setReminderId] = useState(NO_REMINDER);
  const [reminderValues, setReminderValues] = useState<Values>({ header: {}, body: {}, buttons: {} });
  const [testContact, setTestContact] = useState("");
  const [testing, setTesting] = useState(false);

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

  useEffect(() => {
    fetch(`${API}/broadcasts/allowance`, { credentials: "include" })
      .then(async (r) => (r.ok ? setAllowance(await r.json()) : undefined))
      .catch(() => undefined);
  }, []);

  const [importing, setImporting] = useState<File | null>(null);
  const filePicker = useRef<HTMLInputElement>(null);
  const loadUploads = () =>
    fetch(`${API}/contacts/uploads?limit=200`, { credentials: "include" })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (r.ok) setUploads((d.uploads ?? []).filter((u: Upload) => u.status === "DONE" || u.status === "IMPORTING"));
      })
      .catch(() => undefined);
  useEffect(() => {
    void loadUploads();
  }, []);

  // Test sends also need contacts when the audience comes from an upload.
  useEffect(() => {
    const params = new URLSearchParams({ limit: "200" });
    if (search) params.set("q", search);
    fetch(`${API}/contacts?${params}`, { credentials: "include" })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (r.ok) setContacts(d.contacts ?? []);
      })
      .catch(() => undefined);
  }, [search]);

  const template = useMemo(
    () => templates.find((t) => String(t.id) === templateId) ?? null,
    [templates, templateId],
  );

  function pickTemplate(next: string) {
    mediaUploadVersion.current += 1;
    setUploadingMedia(false);
    setTemplateId(next);
    // Clear variable mappings on template changes so obsolete tokens cannot carry over.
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

  const reminder = templates.find((t) => String(t.id) === reminderId) ?? null;

  function pickReminder(next: string) {
    setReminderId(next);
    const picked = templates.find((t) => String(t.id) === next);
    setReminderValues({
      header: {},
      body: {},
      buttons: Object.fromEntries(
        (picked?.variables.buttons ?? [])
          .filter((b) => b.default)
          .map((b) => [String(b.index), b.default as string]),
      ),
    });
  }

  function setReminder(section: keyof Values, key: string, value: string) {
    setReminderValues((v) => ({ ...v, [section]: { ...v[section], [key]: value } }));
  }

  const required = template?.variables;
  const upload = uploads.find((u) => String(u.id) === uploadId) ?? null;
  const recipientCount = audience === "upload" ? (upload?.contacts ?? 0) : selected.size;
  const fields = [
    ...new Set([
      ...(required?.contact_fields ?? []),
      ...(audience === "upload" && upload ? upload.columns : []),
    ]),
  ];

  const missing = [
    ...(required ? missingValues(required, { header, body, buttons }) : []),
    ...(reminder ? missingValues(reminder.variables, reminderValues).map((m) => `reminder ${m}`) : []),
  ];

  // Over the full daily limit, waiting never helps: only "send what fits" is allowed. Over
  // today's allowance only: wait, or send what fits.
  const overDailyLimit =
    !!allowance?.known && allowance.limit != null && recipientCount > allowance.limit;
  const available = allowance?.available ?? null;
  const overAllowance = available != null && recipientCount > available;
  const limitChoiceMissing =
    overAllowance && (onLimit === "skip" ? available === 0 : overDailyLimit);

  const marketing = template?.category === "MARKETING" || reminder?.category === "MARKETING";
  const scheduledDate = scheduleAt ? new Date(scheduleAt) : null;
  const scheduleInPast = !!scheduledDate && scheduledDate <= new Date();
  const variables = { header, body, buttons };
  const previewValues = {
    header: forPreview(header),
    body: forPreview(body),
    media: { url: header.media, name: header.filename || header.media?.split(/[?#]/)[0].split("/").pop() },
  };

  const blocked =
    uploadingMedia ||
    !template ||
    !template.sendable ||
    (reminder !== null && !reminder.sendable) ||
    !name.trim() ||
    !recipientCount ||
    limitChoiceMissing ||
    missing.length > 0 ||
    (marketing && !consent) ||
    scheduleInPast;

  async function uploadAttachment(file: File) {
    const version = ++mediaUploadVersion.current;
    setUploadingMedia(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${API}/broadcasts/media`, {
        method: "POST",
        credentials: "include",
        body: form,
      });
      const data = await res.json().catch(() => ({}));
      if (version !== mediaUploadVersion.current) return;
      if (!res.ok) throw new Error(formatError(data.detail, "Could not upload the attachment"));
      const expected = required?.header.format?.toLowerCase();
      if (data.media_type !== expected)
        throw new Error(`Choose a file for the ${expected} header`);
      setHeader((h) => ({ ...h, media: "", media_id: data.media_id, filename: data.filename }));
    } catch (error) {
      if (version === mediaUploadVersion.current)
        toast.error(error instanceof Error ? error.message : "Could not upload the attachment");
    } finally {
      if (version === mediaUploadVersion.current) setUploadingMedia(false);
    }
  }

  async function onTest() {
    if (!template || !testContact) return;
    setTesting(true);
    try {
      const res = await fetch(`${API}/broadcasts/test`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          template_id: template.id,
          variables,
          contact_id: testContact,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) toast.error(formatError(data.detail, "The test send failed"));
      else toast.success(data.message ?? "Test sent");
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setTesting(false);
    }
  }

  async function onSend() {
    if (!template) return;
    setSending(true);
    try {
      const res = await fetch(`${API}/broadcasts`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "Idempotency-Key": requestKey.current },
        body: JSON.stringify({
          name: name.trim(),
          template_id: template.id,
          ...(audience === "upload"
            ? { upload_id: uploadId }
            : { contact_ids: [...selected] }),
          variables,
          // toISOString carries the offset (Z), which the API insists on.
          scheduled_at: scheduledDate ? scheduledDate.toISOString() : null,
          on_limit: overAllowance ? onLimit : "wait",
          retry_held_back: template.category === "MARKETING" && retryHeldBack,
          ...(reminder
            ? { reminder_template_id: reminder.id, reminder_variables: reminderValues }
            : {}),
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

  const hasValues = !!required && !!(
    required.header.tokens.length ||
    required.header.media ||
    required.header.location ||
    required.body.tokens.length ||
    required.buttons.length
  );

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <BackHeader
        back={<Link to="/dashboard/broadcasts" aria-label="Back to campaigns" className={backBtn}><BackIcon /></Link>}
        title="New campaign"
        subtitle="WhatsApp only accepts a pre-approved template outside the 24-hour customer service window, so a campaign is always a template send."
      />
      <div className="grid items-start gap-4 lg:grid-cols-[1fr_340px]">
      <div className="flex min-w-0 flex-col gap-4">
      <Card>
        <CardHeader>
          <CardTitle className="op-step" data-step="1">Basics</CardTitle>
          <CardDescription>Name it for your records and pick the approved template to send.</CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-6">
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

        </CardContent>
      </Card>

      {hasValues ? (
        <Card>
          <CardHeader>
            <CardTitle className="op-step" data-step="2">Values</CardTitle>
            <CardDescription>
              {required.parameter_format === "NAMED"
                ? "This template uses named variables."
                : "This template uses numbered variables."}{" "}
              Pick a contact field to personalise per recipient, or type one
              value for everyone.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4">
            {required.header.media ? (
              <div className="grid gap-1.5">
                <Label htmlFor="header-file">Upload {required.header.format} attachment</Label>
                <Input
                  id="header-file"
                  type="file"
                  accept={MEDIA_ACCEPT[required.header.format ?? ""] ?? "application/pdf"}
                  disabled={uploadingMedia || sending || testing}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) void uploadAttachment(file);
                    e.target.value = "";
                  }}
                />
                {uploadingMedia ? <p className="text-xs text-muted-foreground">Uploading attachment…</p> : header.media_id ? (
                  <p className="text-xs text-muted-foreground">Uploaded: {header.filename}</p>
                ) : null}
                <Label htmlFor="header-media">
                  Or use a public {required.header.format?.toLowerCase()} URL
                </Label>
                <Input
                  id="header-media"
                  value={header.media ?? ""}
                  placeholder="https://example.com/banner.jpg"
                  disabled={uploadingMedia}
                  onChange={(e) =>
                    setHeader((h) => ({ ...h, media: e.target.value, media_id: "", filename: "" }))
                  }
                />
                <p className="text-xs text-muted-foreground">
                  Upload the file to attach it directly. If you use a URL,
                  WhatsApp must be able to download it without signing in.
                </p>
              </div>
            ) : null}

            {required.header.location ? (
              <div className="grid gap-1.5">
                <Label>Location header</Label>
                <div className="grid grid-cols-2 gap-2">
                  {(["latitude", "longitude", "name", "address"] as const).map((key) => (
                    <Input
                      key={key}
                      value={header[key] ?? ""}
                      placeholder={
                        key === "latitude"
                          ? "Latitude, e.g. 12.9716"
                          : key === "longitude"
                            ? "Longitude, e.g. 77.5946"
                            : `${key[0].toUpperCase()}${key.slice(1)} (optional)`
                      }
                      onChange={(e) => setHeader((h) => ({ ...h, [key]: e.target.value }))}
                    />
                  ))}
                </div>
                <p className="text-xs text-muted-foreground">
                  The same pin is sent to every recipient.
                </p>
              </div>
            ) : null}

            {required.header.tokens.map((token) => (
              <VariableInput
                key={`h-${token}`}
                label={`Header {{${token}}}`}
                value={header[token] ?? ""}
                fields={fields}
                onChange={(next) => setHeader((h) => ({ ...h, [token]: next }))}
              />
            ))}

            {required.body.tokens.map((token) => (
              <VariableInput
                key={`b-${token}`}
                label={`Body {{${token}}}`}
                value={body[token] ?? ""}
                fields={fields}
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
                fields={fields}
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
          <CardTitle className="op-step" data-step={hasValues ? 3 : 2}>Reminder (optional)</CardTitle>
          <CardDescription>
            A second template, sent 24 hours after this broadcast finishes to
            everyone who got it and hasn&rsquo;t replied.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-4">
          <Select value={reminderId} onValueChange={pickReminder}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={NO_REMINDER}>No reminder</SelectItem>
              {templates.map((t) => (
                // ponytail: no attachment or location headers here, so the reminder needs no
                // second upload flow; add one if reminders need media.
                <SelectItem
                  key={t.id}
                  value={String(t.id)}
                  disabled={!t.sendable || t.variables.header.media || t.variables.header.location}
                >
                  {t.name} · {t.category} · {t.language}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {reminder?.components?.body?.text ? (
            <pre className="whitespace-pre-wrap rounded border bg-muted/40 p-3 text-sm">
              {reminder.components.body.text}
            </pre>
          ) : null}
          {reminder?.variables.header.tokens.map((token) => (
            <VariableInput
              key={`rh-${token}`}
              label={`Header {{${token}}}`}
              value={reminderValues.header[token] ?? ""}
              fields={fields}
              onChange={(next) => setReminder("header", token, next)}
            />
          ))}
          {reminder?.variables.body.tokens.map((token) => (
            <VariableInput
              key={`rb-${token}`}
              label={`Body {{${token}}}`}
              value={reminderValues.body[token] ?? ""}
              fields={fields}
              onChange={(next) => setReminder("body", token, next)}
            />
          ))}
          {reminder?.variables.buttons.map((button) => (
            <VariableInput
              key={`rbtn-${button.index}`}
              label={button.label || `Button ${button.index + 1}`}
              value={reminderValues.buttons[String(button.index)] ?? ""}
              fields={fields}
              onChange={(next) => setReminder("buttons", String(button.index), next)}
            />
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="op-step" data-step={hasValues ? 4 : 3}>Recipients</CardTitle>
          <CardDescription>
            Each number gets one message. People who opted out are skipped automatically.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-4">
          <div role="radiogroup" aria-label="Who to send to" className="grid min-w-0 gap-2 sm:grid-cols-2">
            {([
              ["upload", "Everyone in a file", "A CSV or Excel list you imported", "M7.5 3.5h6l5 5v10a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2zM13.5 3.5v5h5"],
              ["selected", "Pick contacts", "Tick people from your contact list", "M9.5 5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM3.5 19.5c.8-3.2 3.2-5 6-5s5.2 1.8 6 5M16 5.5a3 3 0 0 1 0 6"],
            ] as const).map(([value, title, sub, d]) => {
              const on = audience === value;
              return (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => setAudience(value)}
                  className={`flex cursor-pointer items-center gap-3 rounded-2xl border p-3.5 text-left ${on ? "border-[#C2410C] bg-[var(--op-peach-2)] shadow-[0_0_0_3px_rgba(226,86,15,0.12)]" : "border-[var(--op-line)] bg-[var(--op-card)] hover:border-[var(--op-line-3)]"}`}
                >
                  <span className={`flex size-9 flex-none items-center justify-center rounded-xl ${on ? "bg-[#C2410C]" : "bg-[var(--op-peach)]"}`}>
                    <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke={on ? "#FFFFFF" : "#C2410C"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>
                  </span>
                  <span className="min-w-0">
                    <span className="block text-[14px] font-semibold text-[var(--op-ink)]">{title}</span>
                    <span className="block text-[12px] text-[var(--op-muted)]">{sub}</span>
                  </span>
                </button>
              );
            })}
          </div>

          {audience === "upload" ? (
            <div className="grid gap-1.5">
              <input
                ref={filePicker}
                type="file"
                accept=".csv,.xlsx"
                hidden
                onChange={(e) => {
                  setImporting(e.target.files?.[0] ?? null);
                  e.target.value = "";
                }}
              />
              {importing ? (
                <div className="flex flex-col gap-4 rounded-xl border border-[var(--op-line)] p-4">
                  <ImportContacts
                    key={`${importing.name}-${importing.lastModified}`}
                    picked={importing}
                    onDone={(u) => {
                      void loadUploads().then(() => setUploadId(String(u.id)));
                      setImporting(null);
                    }}
                  />
                  <Button type="button" variant="ghost" size="sm" className="self-start" onClick={() => setImporting(null)}>
                    Cancel
                  </Button>
                </div>
              ) : uploads.length ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Select value={uploadId} onValueChange={setUploadId}>
                    <SelectTrigger className="w-full sm:w-96">
                      <SelectValue placeholder="Pick a file" />
                    </SelectTrigger>
                    <SelectContent>
                      {uploads.map((u) => (
                        <SelectItem key={u.id} value={String(u.id)} disabled={u.status !== "DONE"}>
                          {u.file_name} ·{" "}
                          {u.status === "DONE"
                            ? `${u.contacts} contacts`
                            : u.rows_total
                              ? `importing, ${Math.floor((100 * u.rows_done) / u.rows_total)}%`
                              : "still being sent"}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Button type="button" variant="outline" size="sm" onClick={() => filePicker.current?.click()}>
                    Import a new file
                  </Button>
                </div>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-[var(--op-line)] px-4 py-3">
                  <div>
                    <div className="text-[14px] font-semibold text-[var(--op-ink)]">No imported files yet</div>
                    <div className="text-xs text-[var(--op-muted)]">Import a CSV or Excel file to send this campaign to everyone in it.</div>
                  </div>
                  <Button type="button" size="sm" onClick={() => filePicker.current?.click()}>
                    Import a file
                  </Button>
                </div>
              )}
            </div>
          ) : null}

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
                      <Avatar name={c.name} size={28} />
                      <span className="flex-1">{c.name}</span>
                      {c.opted_out ? (
                        <Badge variant="outline" className="text-xs">
                          opted out
                        </Badge>
                      ) : null}
                      <span className="font-mono text-xs text-muted-foreground">
                        +{[c.phone?.country_code, c.phone?.number].filter(Boolean).join(" ")}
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
                narrow, or upload a file for big lists.
              </p>
            </>
          ) : null}
          {allowance ? (
            <p className="text-xs text-muted-foreground">
              {!allowance.known
                ? "Meta's daily messaging limit couldn't be checked."
                : allowance.unlimited
                  ? "Meta's daily messaging limit: unlimited."
                  : `Meta allows ${allowance.limit?.toLocaleString()} different people per 24 hours. ` +
                    `${allowance.used.toLocaleString()} messaged by OpenPing in the last 24 hours, ` +
                    `${allowance.available?.toLocaleString()} left. Messages sent outside OpenPing ` +
                    `from this WhatsApp account aren't counted, so the real number left may be lower.`}
            </p>
          ) : null}
          {overAllowance && available != null ? (
            <div className="grid gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm dark:bg-amber-950/30">
              <p className="font-medium">
                This campaign can only send {available.toLocaleString()} of its{" "}
                {recipientCount.toLocaleString()} messages right now. After that, the remaining{" "}
                {(recipientCount - available).toLocaleString()} numbers won&rsquo;t be sent.
              </p>
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name="on-limit"
                  className="mt-1"
                  checked={onLimit === "skip"}
                  disabled={available === 0}
                  onChange={() => setOnLimit("skip")}
                />
                <span>
                  Send to the first {available.toLocaleString()} now and skip the rest. Skipped
                  numbers show in the report, so you can send to them later.
                  {available === 0 ? " (Nothing is left today.)" : ""}
                </span>
              </label>
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name="on-limit"
                  className="mt-1"
                  checked={onLimit === "wait"}
                  disabled={overDailyLimit}
                  onChange={() => setOnLimit("wait")}
                />
                <span>
                  {overDailyLimit
                    ? `Wait for the limit to reset: not possible, ${recipientCount.toLocaleString()} is more than Meta allows in any 24 hours (${allowance?.limit?.toLocaleString()}).`
                    : "Wait until Meta's limit has room for everyone, then send them all. Checks every hour."}
                </span>
              </label>
              <p className="text-xs text-muted-foreground">
                Or split the list into smaller uploads and send them on different days.
              </p>
            </div>
          ) : null}
          {recipientCount > LARGE_SEND ? (
            <p className="text-xs text-amber-700">
              Large send. Meta&rsquo;s daily messaging limit for your account,
              and its pacing of big campaigns, may hold some of these back —
              the broadcast keeps retrying the rest by itself.
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="op-step" data-step={hasValues ? 5 : 4}>Check and send</CardTitle>
          <CardDescription>
            Send the real message to one of your contacts first, then send now
            or pick a time.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-4">
          <div className="flex flex-wrap items-end gap-2">
            <div className="grid gap-1.5">
              <Label>Test send</Label>
              <Select value={testContact} onValueChange={setTestContact}>
                <SelectTrigger className="w-full sm:w-72">
                  <SelectValue placeholder="Pick a contact" />
                </SelectTrigger>
                <SelectContent>
                  {contacts
                    .filter((c) => !c.opted_out)
                    .map((c) => (
                      <SelectItem key={c.id} value={String(c.id)}>
                        {c.name} · +{[c.phone?.country_code, c.phone?.number].filter(Boolean).join(" ")}
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </div>
            <Button
              variant="outline"
              onClick={onTest}
              disabled={!template?.sendable || !testContact || missing.length > 0 || testing || uploadingMedia}
            >
              {testing ? "Sending test…" : "Send test"}
            </Button>
          </div>

          <div className="grid gap-1.5">
            <Label htmlFor="schedule-at">Send at (optional)</Label>
            <Input
              id="schedule-at"
              type="datetime-local"
              className="w-64"
              value={scheduleAt}
              onChange={(e) => setScheduleAt(e.target.value)}
            />
            <p className={`text-xs ${scheduleInPast ? "text-destructive" : "text-muted-foreground"}`}>
              {scheduleInPast
                ? "That time has passed — pick a later one, or clear it to send now."
                : "Your local time. Leave empty to send now. A scheduled broadcast can be cancelled until it starts."}
            </p>
          </div>

          {template?.category === "MARKETING" ? (
            <label className="flex items-start gap-2 text-sm">
              <Checkbox
                checked={retryHeldBack}
                onCheckedChange={(checked) => setRetryHeldBack(checked === true)}
              />
              <span>
                Do you want to retry after 24 hours?
                <span className="block text-xs text-muted-foreground">
                  Meta sometimes holds a marketing message back when a person has had
                  a lot of them. Those people get it once more 24 hours later.
                </span>
              </span>
            </label>
          ) : null}

          {marketing ? (
            <label className="flex items-start gap-2 text-sm">
              <Checkbox
                checked={consent}
                onCheckedChange={(checked) => setConsent(checked === true)}
              />
              <span>
                These contacts agreed to receive marketing messages from us on
                WhatsApp. Meta requires opt-in; messaging people who did not
                agree gets numbers blocked and accounts restricted.
              </span>
            </label>
          ) : null}
        </CardContent>
      </Card>

      </div>

      {/* Preview, summary and the send button stay in view while the form scrolls. */}
      <aside className="flex flex-col gap-4 lg:sticky lg:top-4">
        <div className="rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] p-5">
          <p className="m-0 mb-3 text-sm font-medium">Message</p>
          <TemplatePreview components={template?.components} values={previewValues} emptyText="Pick a template to see the message." />
        </div>

        <div className="flex flex-col gap-3 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] p-5">
          <dl className="m-0 flex flex-col text-[13px]">
            {[
              ["Template", template ? template.name : "—"],
              ["Recipients", recipientCount ? recipientCount.toLocaleString() : "—"],
              ["When", scheduledDate ? scheduledDate.toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "Now"],
              ["Reminder", reminder ? reminder.name : "None"],
            ].map(([k, v]) => (
              <div key={k} className="flex justify-between gap-3 border-b border-[var(--op-line-2)] py-2 last:border-b-0">
                <dt className="text-[var(--op-muted)]">{k}</dt>
                <dd className="m-0 truncate font-medium" title={v}>{v}</dd>
              </div>
            ))}
          </dl>
          {missing.length ? (
            <p className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-[13px] text-[var(--op-bad)]">Fill in: {missing.join(", ")}</p>
          ) : !template || !recipientCount ? (
            <p className="m-0 text-[13px] text-[var(--op-warn)]">{!template && !recipientCount ? "Pick a template and some recipients." : !template ? "Pick a template." : "Pick some recipients."}</p>
          ) : null}
          <Button onClick={onSend} disabled={blocked || sending} className="h-12 w-full text-[15px] font-semibold">
            {sending
              ? "Starting…"
              : scheduledDate
                ? `Schedule for ${recipientCount}`
                : `Send to ${recipientCount}`}
          </Button>
          <Link to="/dashboard/broadcasts" className="text-center text-[13px] font-semibold text-[var(--op-muted)] no-underline hover:text-[var(--op-ink)]">Cancel</Link>
        </div>
      </aside>
      </div>
    </div>
  );
}
