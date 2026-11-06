import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { BackHeader, BackIcon, backBtn, card } from "@/components/op";
import {
  FileIcon,
  FileSpreadsheetIcon,
  ImageIcon,
  MapPinIcon,
  MessageSquareIcon,
  UploadIcon,
  UserIcon,
  UsersIcon,
  VideoIcon,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import type { PreviewValue, TemplateComponents } from "@/lib/template-preview";
import { TemplatePreview } from "@/components/template-preview";
import { LocationPaste } from "@/components/location-paste";
import { field, hintCls } from "../templates/-form-parts";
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
  created_at: string;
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

const HEADER_ICONS: Record<string, LucideIcon> = {
  IMAGE: ImageIcon,
  VIDEO: VideoIcon,
  DOCUMENT: FileIcon,
  LOCATION: MapPinIcon,
};

const headerIcon = (format: string | null | undefined) => HEADER_ICONS[format ?? ""] ?? MessageSquareIcon;

const contactCount = (n: number) => `${n.toLocaleString()} ${n === 1 ? "contact" : "contacts"}`;

// Files often share a name ("Untitled spreadsheet.xlsx"), so the date tells them apart.
const fileSummary = (u: Upload) =>
  `${contactCount(u.contacts)} · uploaded ${new Date(u.created_at).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })}`;

const phoneOf = (c: Contact) => `+${[c.phone?.country_code, c.phone?.number].filter(Boolean).join(" ")}`;

const titleCase = (s: string) => `${s[0]?.toUpperCase() ?? ""}${s.slice(1).toLowerCase()}`;

type RowProps = { Icon: LucideIcon; title: string; sub?: string; badge?: string };

function RowText({ Icon, title, sub, badge, on = false }: RowProps & { on?: boolean }) {
  return (
    <>
      <span className={`flex size-9 flex-none items-center justify-center rounded-xl ${on ? "bg-[#C2410C] text-white" : "bg-[var(--op-peach)] text-[#C2410C]"}`}>
        <Icon aria-hidden="true" className="size-[17px]" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="truncate text-[14px] font-semibold text-[var(--op-ink)]">{title}</span>
          {badge ? <Badge variant="outline" className="flex-none text-[11px]">{badge}</Badge> : null}
        </span>
        {sub ? <span className="block truncate text-[12px] text-[var(--op-muted)]">{sub}</span> : null}
      </span>
    </>
  );
}

/* One option in a list: a template, a contact file, or a test contact. */
function PickRow({ onClick, disabled = false, ...row }: RowProps & { onClick: () => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="flex w-full cursor-pointer items-center gap-3 rounded-2xl border border-[var(--op-line)] bg-[var(--op-card)] p-3 text-left hover:border-[var(--op-line-3)] disabled:cursor-default disabled:opacity-50"
    >
      <RowText {...row} />
    </button>
  );
}

/* The option already chosen, with a way to change it. */
function ChosenRow({ action, onAction, ...row }: RowProps & { action: string; onAction: () => void }) {
  return (
    <div className="flex items-center gap-3 rounded-2xl border border-[#C2410C] bg-[var(--op-peach-2)] p-3 shadow-[0_0_0_3px_rgba(226,86,15,0.12)]">
      <RowText {...row} on />
      <Button type="button" variant="outline" size="sm" onClick={onAction}>
        {action}
      </Button>
    </div>
  );
}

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
            placeholder="Text everyone sees"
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

// What still needs a value before this template can be sent.
function missingValues(required: RequiredVariables, { header, body, buttons }: Values): string[] {
  const missing: string[] = [];
  for (const token of required.header.tokens)
    if (!header[token]?.trim()) missing.push(`fill in title {{${token}}}`);
  if (required.header.media && !header.media_id?.trim() && !header.media?.trim())
    missing.push(`add the ${(required.header.format ?? "media").toLowerCase()}`);
  for (const token of required.body.tokens)
    if (!body[token]?.trim()) missing.push(`fill in message {{${token}}}`);
  for (const button of required.buttons)
    if (!buttons[String(button.index)]?.trim()) missing.push(`fill in ${button.label || "the button value"}`);
  if (required.header.location)
    for (const key of ["latitude", "longitude"])
      if (!header[key]?.trim() || Number.isNaN(Number(header[key])))
        missing.push(`add the location ${key}`);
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
  const [templatesLoaded, setTemplatesLoaded] = useState(false);
  const [templateId, setTemplateId] = useState("");
  const [changingTemplate, setChangingTemplate] = useState(false);
  const [templateSearch, setTemplateSearch] = useState("");
  const [name, setName] = useState("");
  const [loadError, setLoadError] = useState("");
  const [sending, setSending] = useState(false);

  const [header, setHeader] = useState<Record<string, string>>({});
  const [uploadingMedia, setUploadingMedia] = useState(false);
  // The API only returns a Meta media id, which can't be shown, so preview the picked file itself.
  const [mediaPreview, setMediaPreview] = useState("");
  const mediaPicker = useRef<HTMLInputElement>(null);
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
  const [changingFile, setChangingFile] = useState(false);

  const [sendLater, setSendLater] = useState(false);
  const [scheduleAt, setScheduleAt] = useState(""); // datetime-local, local time
  const [consent, setConsent] = useState(false);
  // More contacts than Meta's daily limit has room for: wait for room, or send what fits and skip the rest.
  const [onLimit, setOnLimit] = useState<"wait" | "skip">("wait");
  // Marketing only: Meta holds some messages back (131049) and says to try again a day later.
  const [retryHeldBack, setRetryHeldBack] = useState(false);
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [testSearch, setTestSearch] = useState("");
  const [testContact, setTestContact] = useState<Contact | null>(null);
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
      )
      .finally(() => setTemplatesLoaded(true));
  }, []);

  useEffect(() => {
    fetch(`${API}/broadcasts/allowance`, { credentials: "include" })
      .then(async (r) => (r.ok ? setAllowance(await r.json()) : undefined))
      .catch(() => undefined);
  }, []);

  useEffect(() => () => {
    if (mediaPreview) URL.revokeObjectURL(mediaPreview);
  }, [mediaPreview]);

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

  useEffect(() => {
    let stale = false;
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ limit: "20" });
      if (testSearch) params.set("q", testSearch);
      fetch(`${API}/contacts?${params}`, { credentials: "include" })
        .then(async (r) => {
          const d = await r.json().catch(() => ({}));
          if (r.ok && !stale) setContacts(d.contacts ?? []);
        })
        .catch(() => undefined);
    }, testSearch ? 250 : 0);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [testSearch]);

  const template = useMemo(
    () => templates.find((t) => String(t.id) === templateId) ?? null,
    [templates, templateId],
  );

  const templateMatches = useMemo(() => {
    const q = templateSearch.trim().toLowerCase();
    if (!q) return templates;
    return templates.filter((t) => `${t.name} ${t.components?.body?.text ?? ""}`.toLowerCase().includes(q));
  }, [templates, templateSearch]);

  function pickTemplate(next: string) {
    mediaUploadVersion.current += 1;
    setUploadingMedia(false);
    setMediaPreview("");
    setTemplateId(next);
    setChangingTemplate(false);
    setTemplateSearch("");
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

  const required = template?.variables;
  const upload = uploads.find((u) => String(u.id) === uploadId) ?? null;
  const recipientCount = audience === "upload" ? (upload?.contacts ?? 0) : pickedIds.length;
  const fields = [
    ...new Set([
      ...(required?.contact_fields ?? []),
      ...(audience === "upload" && upload ? upload.columns : []),
    ]),
  ];

  const missing = [
    ...(required ? missingValues(required, { header, body, buttons }) : []),
  ];

  // Over the full daily limit, waiting never helps: only "send what fits" is allowed. Over
  // today's allowance only: wait, or send what fits.
  const overDailyLimit =
    !!allowance?.known && allowance.limit != null && recipientCount > allowance.limit;
  const available = allowance?.available ?? null;
  const overAllowance = available != null && recipientCount > available;
  const limitChoiceMissing =
    overAllowance && (onLimit === "skip" ? available === 0 : overDailyLimit);

  const marketing = template?.category === "MARKETING";
  const scheduledDate = sendLater && scheduleAt ? new Date(scheduleAt) : null;
  const scheduleInPast = !!scheduledDate && scheduledDate <= new Date();
  const variables = { header, body, buttons };
  const previewValues = {
    header: forPreview(header),
    body: forPreview(body),
    media: { url: mediaPreview || header.media, name: header.filename || header.media?.split(/[?#]/)[0].split("/").pop() },
  };

  // Every reason Send is disabled, so the button is never greyed out without saying why.
  const todo = [
    !name.trim() && "add a campaign name",
    !template && "choose a template",
    template && !template.sendable && (template.reason ?? "choose a template that can be sent"),
    uploadingMedia && "wait for the attachment to upload",
    ...missing,
    !recipientCount && "choose who to send to",
    limitChoiceMissing && "choose what to do about Meta's daily limit",
    sendLater && !scheduleAt && "pick a date and time",
    scheduleInPast && "pick a later time",
    marketing && !consent && "confirm these contacts agreed to marketing messages",
  ].filter(Boolean);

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
      setMediaPreview(URL.createObjectURL(file));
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
          contact_id: testContact.id,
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
            : { contact_ids: pickedIds }),
          variables,
          // toISOString carries the offset (Z), which the API insists on.
          scheduled_at: scheduledDate ? scheduledDate.toISOString() : null,
          on_limit: overAllowance ? onLimit : "wait",
          retry_held_back: template.category === "MARKETING" && retryHeldBack,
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
  const hasPerContactValues = !!required && !!(
    required.header.tokens.length ||
    required.body.tokens.length ||
    required.buttons.length
  );
  const mediaKind = required?.header.format?.toLowerCase() ?? "file";

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <BackHeader
        back={<Link to="/dashboard/broadcasts" aria-label="Back to campaigns" className={backBtn}><BackIcon /></Link>}
        title="New campaign"
        subtitle="Send one approved WhatsApp message to a list of people, in three steps."
      />
      <div className="grid items-start gap-4 lg:grid-cols-[1fr_340px]">
      <div className="flex min-w-0 flex-col gap-4">
      <Card>
        <CardHeader>
          <CardTitle className="op-step" data-step="1">Name and message</CardTitle>
          <CardDescription>Name this campaign, then choose the message to send.</CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-6">
          {loadError ? <p className="text-sm text-destructive">{loadError}</p> : null}

          <div className="grid gap-1.5">
            <Label htmlFor="broadcast-name">Campaign Name</Label>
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

          <div className="grid gap-2">
            <Label>Template</Label>
            {template && !changingTemplate ? (
              <ChosenRow
                Icon={headerIcon(template.variables.header.format)}
                title={template.name}
                sub={template.language}
                badge={titleCase(template.category)}
                action="Change"
                onAction={() => setChangingTemplate(true)}
              />
            ) : templates.length ? (
              <>
                {templates.length > 6 ? (
                  <Input
                    aria-label="Search templates"
                    value={templateSearch}
                    placeholder="Search templates"
                    onChange={(e) => setTemplateSearch(e.target.value)}
                  />
                ) : null}
                <div className="grid max-h-80 gap-2 overflow-y-auto">
                  {templateMatches.map((t) => (
                    <PickRow
                      key={t.id}
                      Icon={headerIcon(t.variables.header.format)}
                      title={t.name}
                      sub={t.sendable ? (t.components?.body?.text ?? t.language) : (t.reason ?? "Can't be sent")}
                      badge={titleCase(t.category)}
                      disabled={!t.sendable}
                      onClick={() => pickTemplate(String(t.id))}
                    />
                  ))}
                  {templateMatches.length ? null : (
                    <p className="p-3 text-sm text-muted-foreground">No templates match.</p>
                  )}
                </div>
              </>
            ) : !templatesLoaded ? (
              <p className="text-sm text-muted-foreground">Loading templates…</p>
            ) : loadError ? null : (
              <p className="rounded-xl border border-dashed border-[var(--op-line-3)] p-4 text-sm text-muted-foreground">
                No approved templates yet.{" "}
                <Link className="underline" to="/dashboard/templates">
                  Go to Templates
                </Link>{" "}
                to create one or check its status.
              </p>
            )}
          </div>

          {hasValues ? (
            <div className="grid gap-4 border-t border-[var(--op-line)] pt-5">
              <div>
                <p className="m-0 text-sm font-medium">Fill in the message</p>
                <p className="m-0 mt-0.5 text-xs text-muted-foreground">
                  Check the preview as you go.
                  {hasPerContactValues
                    ? " Use a contact's details to personalise a blank, or type the same text for everyone."
                    : ""}
                  {hasPerContactValues && audience === "upload" && !upload
                    ? " Your file's columns appear here once you choose it in step 2."
                    : ""}
                </p>
              </div>

              {required.header.media ? (
                <div className="grid gap-2">
                  <Label>{titleCase(mediaKind)} to send</Label>
                  <input
                    ref={mediaPicker}
                    type="file"
                    hidden
                    aria-label={`Upload ${mediaKind}`}
                    accept={MEDIA_ACCEPT[required.header.format ?? ""] ?? "application/pdf"}
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) void uploadAttachment(file);
                      e.target.value = "";
                    }}
                  />
                  {header.media_id ? (
                    <ChosenRow
                      Icon={headerIcon(required.header.format)}
                      title={header.filename}
                      sub="Uploaded"
                      action="Remove"
                      onAction={() => {
                        setHeader((h) => ({ ...h, media_id: "", filename: "" }));
                        setMediaPreview("");
                      }}
                    />
                  ) : (
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        disabled={uploadingMedia || sending || testing}
                        onClick={() => mediaPicker.current?.click()}
                      >
                        <UploadIcon aria-hidden="true" />
                        {uploadingMedia ? "Uploading…" : `Upload ${mediaKind}`}
                      </Button>
                      <span className="text-xs text-muted-foreground">or</span>
                      <Input
                        aria-label={`Link to the ${mediaKind}`}
                        className="min-w-52 flex-1"
                        value={header.media ?? ""}
                        placeholder={`Paste a public link to the ${mediaKind}`}
                        disabled={uploadingMedia}
                        onChange={(e) => {
                          setMediaPreview("");
                          setHeader((h) => ({ ...h, media: e.target.value, media_id: "", filename: "" }));
                        }}
                      />
                    </div>
                  )}
                  <p className="text-xs text-muted-foreground">
                    The preview shows the template&rsquo;s sample until you add yours. A link must
                    open without signing in, or WhatsApp can&rsquo;t download it.
                  </p>
                </div>
              ) : null}

              {required.header.location ? (
                <div className="grid gap-1.5">
                  <Label>Location</Label>
                  <LocationPaste labelClass={hintCls} inputClass={field} onFound={(place) => setHeader((h) => ({ ...h, ...place }))} />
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
                  label={`Title {{${token}}}`}
                  value={header[token] ?? ""}
                  fields={fields}
                  onChange={(next) => setHeader((h) => ({ ...h, [token]: next }))}
                />
              ))}

              {required.body.tokens.map((token) => (
                <VariableInput
                  key={`b-${token}`}
                  label={`Message {{${token}}}`}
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
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="op-step" data-step="2">Recipients</CardTitle>
          <CardDescription>
            Choose who gets it. Each number gets one message, and people who opted out are skipped automatically.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-4">
          {audience === "selected" ? (
            <ChosenRow
              Icon={UsersIcon}
              title={`${contactCount(pickedIds.length)} selected`}
              sub="Chosen on your Contacts page"
              action="Use a file instead"
              onAction={() => setAudience("upload")}
            />
          ) : (
            <div className="grid gap-2">
              <input
                ref={filePicker}
                type="file"
                accept=".csv,.xlsx"
                hidden
                aria-label="Upload a contact file"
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
                      setChangingFile(false);
                    }}
                  />
                  <Button type="button" variant="ghost" size="sm" className="self-start" onClick={() => setImporting(null)}>
                    Cancel
                  </Button>
                </div>
              ) : upload && !changingFile ? (
                <ChosenRow
                  Icon={FileSpreadsheetIcon}
                  title={upload.file_name}
                  sub={fileSummary(upload)}
                  action="Change"
                  onAction={() => setChangingFile(true)}
                />
              ) : (
                <>
                  {uploads.length ? (
                    <>
                      <Label>Your contact files</Label>
                      <div className="grid max-h-64 gap-2 overflow-y-auto">
                        {uploads.map((u) => (
                          <PickRow
                            key={u.id}
                            Icon={FileSpreadsheetIcon}
                            title={u.file_name}
                            sub={
                              u.status === "DONE"
                                ? fileSummary(u)
                                : u.rows_total
                                  ? `Importing, ${Math.floor((100 * u.rows_done) / u.rows_total)}%`
                                  : "Still uploading"
                            }
                            disabled={u.status !== "DONE"}
                            onClick={() => {
                              setUploadId(String(u.id));
                              setChangingFile(false);
                            }}
                          />
                        ))}
                      </div>
                    </>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => filePicker.current?.click()}
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => {
                      e.preventDefault();
                      setImporting(e.dataTransfer.files[0] ?? null);
                    }}
                    className="flex w-full cursor-pointer flex-col items-center gap-1 rounded-2xl border border-dashed border-[var(--op-line-3)] bg-transparent px-4 py-5 text-center hover:border-[#C2410C]"
                  >
                    <UploadIcon aria-hidden="true" className="size-5 text-[#C2410C]" />
                    <span className="text-[14px] font-semibold text-[var(--op-ink)]">
                      {uploads.length ? "Upload a new file" : "Upload your contact file"}
                    </span>
                    <span className="text-xs text-[var(--op-muted)]">Drop a CSV or Excel file here, or click to choose one.</span>
                  </button>
                  <p className="text-xs text-muted-foreground">
                    Only messaging a few people?{" "}
                    <Link className="underline" to="/dashboard/contacts">
                      Select them on the Contacts page
                    </Link>
                    .
                  </p>
                </>
              )}
            </div>
          )}

          {allowance && recipientCount ? (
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
          <CardTitle className="op-step" data-step="3">Check and send</CardTitle>
          <CardDescription>
            Last step. Choose when it goes out, then press Send below.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-5">
          <div className="grid gap-2">
            <Label>When to send</Label>
            <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
              <label className="flex cursor-pointer items-center gap-2">
                <input type="radio" name="send-when" className="accent-[#C2410C]" checked={!sendLater} onChange={() => setSendLater(false)} />
                Send now
              </label>
              <label className="flex cursor-pointer items-center gap-2">
                <input type="radio" name="send-when" className="accent-[#C2410C]" checked={sendLater} onChange={() => setSendLater(true)} />
                Schedule for later
              </label>
            </div>
            {sendLater ? (
              <div className="grid gap-1.5">
                <Input
                  aria-label="Date and time to send"
                  type="datetime-local"
                  className="w-64"
                  value={scheduleAt}
                  onChange={(e) => setScheduleAt(e.target.value)}
                />
                <p className={`text-xs ${scheduleInPast ? "text-destructive" : "text-muted-foreground"}`}>
                  {scheduleInPast
                    ? "That time has passed. Pick a later one."
                    : "Your local time. You can cancel a scheduled campaign until it starts."}
                </p>
              </div>
            ) : null}
          </div>

          {marketing ? (
            <label className="flex items-start gap-2 text-sm">
              <Checkbox
                checked={consent}
                onCheckedChange={(checked) => setConsent(checked === true)}
              />
              <span>
                These contacts agreed to receive marketing messages from us on
                WhatsApp. <Badge variant="outline" className="text-[11px]">Required</Badge>
                <span className="block text-xs text-muted-foreground">
                  Meta requires opt-in; messaging people who did not agree gets numbers
                  blocked and accounts restricted.
                </span>
              </span>
            </label>
          ) : null}

          {marketing ? (
            <label className="flex items-start gap-2 text-sm">
              <Checkbox
                checked={retryHeldBack}
                onCheckedChange={(checked) => setRetryHeldBack(checked === true)}
              />
              <span>
                Do you want to retry after 24 hours? <span className="text-muted-foreground">(optional)</span>
                <span className="block text-xs text-muted-foreground">
                  Meta sometimes holds a marketing message back when a person has had
                  a lot of them. Those people get it once more 24 hours later.
                </span>
              </span>
            </label>
          ) : null}

          <details className="rounded-xl border border-[var(--op-line)] p-3">
            <summary className="cursor-pointer text-sm font-medium">
              Send a test to one contact first <span className="font-normal text-muted-foreground">(optional)</span>
            </summary>
            <div className="mt-3 grid gap-2">
              {testContact ? (
                <ChosenRow
                  Icon={UserIcon}
                  title={testContact.name}
                  sub={phoneOf(testContact)}
                  action="Change"
                  onAction={() => setTestContact(null)}
                />
              ) : (
                <>
                  <Input
                    aria-label="Search contacts for the test"
                    value={testSearch}
                    placeholder="Search by name or number"
                    onChange={(e) => setTestSearch(e.target.value)}
                  />
                  <div className="grid max-h-48 gap-2 overflow-y-auto">
                    {contacts.filter((c) => !c.opted_out).map((c) => (
                      <PickRow key={c.id} Icon={UserIcon} title={c.name} sub={phoneOf(c)} onClick={() => setTestContact(c)} />
                    ))}
                  </div>
                </>
              )}
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  variant="outline"
                  onClick={onTest}
                  disabled={!template?.sendable || !testContact || missing.length > 0 || testing || uploadingMedia}
                >
                  {testing ? "Sending test…" : "Send test"}
                </Button>
                {!template?.sendable || missing.length > 0 ? (
                  <span className="text-xs text-muted-foreground">Finish the message in step 1 first.</span>
                ) : null}
              </div>
            </div>
          </details>
        </CardContent>
      </Card>

      <div className={`${card} flex flex-col gap-4 p-5`}>
        <dl className="m-0 grid gap-x-6 gap-y-2 text-[13px] sm:grid-cols-4">
          {[
            ["Campaign", name.trim() || "—"],
            ["Template", template ? template.name : "—"],
            ["Recipients", recipientCount ? contactCount(recipientCount) : "—"],
            ["When", scheduledDate ? scheduledDate.toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : sendLater ? "—" : "Now"],
          ].map(([k, v]) => (
            <div key={k} className="min-w-0">
              <dt className="text-[var(--op-muted)]">{k}</dt>
              <dd className="m-0 truncate font-medium" title={v}>{v}</dd>
            </div>
          ))}
        </dl>
        {todo.length ? (
          <p className="m-0 text-[13px] text-[var(--op-warn)]">To send: {todo.join(", ")}.</p>
        ) : null}
        <div className="flex items-center justify-end gap-4">
          <Link to="/dashboard/broadcasts" className="text-[13px] font-semibold text-[var(--op-muted)] no-underline hover:text-[var(--op-ink)]">Cancel</Link>
          <Button onClick={onSend} disabled={todo.length > 0 || sending} className="h-12 px-8 text-[15px] font-semibold">
            {sending
              ? "Starting…"
              : !recipientCount
                ? sendLater ? "Schedule" : "Send"
                : `${sendLater ? "Schedule for" : "Send to"} ${contactCount(recipientCount)}`}
          </Button>
        </div>
      </div>

      </div>

      {/* The preview stays in view while the form scrolls; on phones it sits above the form. */}
      <aside className="order-first lg:sticky lg:top-4 lg:order-none">
        <div className={`${card} p-5`}>
          <p className="m-0 mb-3 text-sm font-medium">Preview</p>
          <TemplatePreview components={template?.components} values={previewValues} emptyText="Pick a template to see the message." />
        </div>
      </aside>
      </div>
    </div>
  );
}
