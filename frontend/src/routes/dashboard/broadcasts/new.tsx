import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { BackHeader, BackIcon, backBtn, card, confirmAction } from "@/components/op";
import {
  ChevronDownIcon,
  FileIcon,
  ImageIcon,
  MapPinIcon,
  MessageSquareIcon,
  TagIcon,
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
import { MEDIA_DAYS_AHEAD, dayOptions, mediaScheduleLimit, timeOptions } from "@/lib/schedule-options";
import type { PreviewValue, TemplateComponents } from "@/lib/template-preview";
import { usePreviewWidth } from "@/lib/use-preview-width";
import { TemplatePreview } from "@/components/template-preview";
import { LocationPaste } from "@/components/location-paste";
import { Extra, MEDIA_SIZE_NOTE, Note, Required, Switch, field, hintCls } from "../templates/-form-parts";
import { ImportContacts } from "../contacts/-import-contacts";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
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

const DROPDOWN = "max-h-72 w-(--radix-select-trigger-width) rounded-xl p-1";
const HOURS_12 = Array.from({ length: 12 }, (_, i) => String(i + 1));
const MINUTES = ["00", "15", "30", "45"];
const pad2 = (n: number) => String(n).padStart(2, "0");
const DROPDOWN_ROW = "rounded-lg py-2 pl-2.5 *:[span]:last:min-w-0 *:[span]:last:flex-1 *:[span]:last:justify-between";

type RowProps = { Icon: LucideIcon; title: string; sub?: string };

function RowText({ Icon, title, sub, on = false }: RowProps & { on?: boolean }) {
  return (
    <>
      <span className={`flex size-9 flex-none items-center justify-center rounded-xl ${on ? "bg-[#C2410C] text-white" : "bg-[var(--op-peach)] text-[#C2410C]"}`}>
        <Icon aria-hidden="true" className="size-[17px]" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[14px] font-semibold text-[var(--op-ink)]">{title}</span>
        {sub ? <span className="block truncate text-[12px] text-[var(--op-muted)]">{sub}</span> : null}
      </span>
    </>
  );
}

/* One option in a list: a contact file or a test contact. */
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

/* One step of the form. Its contents stay mounted while closed, so an import in progress keeps running. */
function Step({ n, title, sub, open, done, summary, alwaysEditable = false, onEdit, children }: {
  n: number;
  title: string;
  sub: string;
  open: boolean;
  done: boolean;
  summary?: string;
  /** Can go incomplete while closed (a late limit check, a finished import), so it must reopen. */
  alwaysEditable?: boolean;
  onEdit: () => void;
  children: React.ReactNode;
}) {
  const section = useRef<HTMLElement>(null);
  const wasOpen = useRef(open);
  useEffect(() => {
    if (open && !wasOpen.current) section.current?.focus();
    wasOpen.current = open;
  }, [open]);
  const finished = done && !open;
  const editable = !open && (done || alwaysEditable);
  return (
    <section ref={section} tabIndex={-1} aria-label={title} className="scroll-mt-4 rounded-xl">
      <Card className={!open && !editable ? "opacity-60" : undefined}>
        <CardHeader>
          <CardTitle className="op-step" data-step={finished ? "✓" : n}>{title}</CardTitle>
          {open ? <CardDescription>{sub}</CardDescription> : editable ? <CardDescription className="truncate">{summary}</CardDescription> : null}
          {editable ? (
            <CardAction>
              <Button type="button" variant="outline" size="sm" onClick={onEdit} aria-label={`Edit ${title}`}>Edit</Button>
            </CardAction>
          ) : null}
        </CardHeader>
        <CardContent className={open ? "grid grid-cols-1 gap-5" : "hidden"}>{children}</CardContent>
      </Card>
    </section>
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
  if (required.header.media && !header.media_id?.trim())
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
  const preview = usePreviewWidth();
  const navigate = useNavigate();

  const [templates, setTemplates] = useState<SendableTemplate[]>([]);
  const [templatesLoaded, setTemplatesLoaded] = useState(false);
  const [templateId, setTemplateId] = useState("");
  const [name, setName] = useState("");
  const [loadError, setLoadError] = useState("");
  const [sending, setSending] = useState(false);

  const [header, setHeader] = useState<Record<string, string>>({});
  const [uploadingMedia, setUploadingMedia] = useState(false);
  // The API only returns a Meta media id, which can't be shown, so preview the picked file itself.
  const [mediaPreview, setMediaPreview] = useState("");
  const [mediaError, setMediaError] = useState("");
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
  const [uploadIds, setUploadIds] = useState<string[]>([]);
  const [openStep, setOpenStep] = useState(1);

  const [sendLater, setSendLater] = useState(false);
  const [scheduleDay, setScheduleDay] = useState(""); // YYYY-MM-DD, local time
  const [scheduleTime, setScheduleTime] = useState(""); // HH:mm, local time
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

  function pickTemplate(next: string) {
    mediaUploadVersion.current += 1;
    setUploadingMedia(false);
    setMediaPreview("");
    setMediaError("");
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

  const required = template?.variables;
  const chosenUploads = uploads.filter((u) => uploadIds.includes(String(u.id)));
  // A person in two files is sent once, so with several files this is the most it can be.
  const recipientCount = audience === "upload" ? chosenUploads.reduce((n, u) => n + u.contacts, 0) : pickedIds.length;
  // Only what every chosen file has: the API keeps just those, so a variable is never empty for someone.
  const sharedColumns = chosenUploads.map((u) => u.columns).reduce<string[]>((a, c) => a.filter((x) => c.includes(x)), chosenUploads[0]?.columns ?? []);
  const fields = [
    ...new Set([
      ...(required?.contact_fields ?? []),
      ...(audience === "upload" ? sharedColumns : []),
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
  const hasMedia = !!required?.header.media;
  const scheduleLimit = hasMedia ? mediaScheduleLimit(new Date()) : undefined;
  const scheduledDate = sendLater && scheduleDay && scheduleTime ? new Date(`${scheduleDay}T${scheduleTime}`) : null;
  const scheduleInPast = !!scheduledDate && scheduledDate <= new Date();
  const variables = { header, body, buttons };
  const previewValues = {
    header: forPreview(header),
    body: forPreview(body),
    media: { url: mediaPreview, name: header.filename },
  };

  // What each step still needs, so a disabled button always says why.
  const todoWho = [
    !name.trim() && "add a campaign name",
    !recipientCount && "choose who to send to",
    limitChoiceMissing && "choose what to do about Meta's daily limit",
  ].filter(Boolean);
  const todoMessage = [
    !template && "choose a template",
    template && !template.sendable && (template.reason ?? "choose a template that can be sent"),
    uploadingMedia && "wait for the attachment to upload",
    ...missing,
  ].filter(Boolean);
  const todoSend = [
    sendLater && !scheduledDate && "pick a day and time",
    scheduleInPast && "pick a later time",
    !!scheduledDate && !!scheduleLimit && scheduledDate > scheduleLimit && "pick an earlier day or time",
    marketing && !consent && "confirm these contacts agreed to marketing messages",
  ].filter(Boolean);
  const blocked = todoWho.length + todoMessage.length + todoSend.length > 0;

  const [schedHour, schedMinute] = (scheduleTime || "09:00").split(":").map(Number);
  const setTimeParts = (hour: number, minute: number) => setScheduleTime(`${pad2(hour)}:${pad2(minute)}`);

  function pickDay(day: string) {
    const times = timeOptions(day, new Date(), scheduleLimit);
    setScheduleDay(day);
    setScheduleTime((current) => (times.some((t) => t.value === current) ? current : (times[0]?.value ?? "")));
  }

  function startScheduling() {
    pickDay(dayOptions(new Date(), scheduleLimit)[0].value);
    setSendLater(true);
  }

  async function uploadAttachment(file: File) {
    const version = ++mediaUploadVersion.current;
    setUploadingMedia(true);
    setMediaError("");
    // Show the file straight away: how the message looks doesn't depend on Meta accepting it.
    setMediaPreview(URL.createObjectURL(file));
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
      if (data.media_type !== expected) {
        setMediaPreview("");
        throw new Error(`Choose a file for the ${expected} header`);
      }
      setHeader((h) => ({ ...h, media_id: data.media_id, filename: data.filename }));
    } catch (error) {
      if (version === mediaUploadVersion.current)
        setMediaError(error instanceof Error ? error.message : "Could not upload the attachment");
    } finally {
      if (version === mediaUploadVersion.current) setUploadingMedia(false);
    }
  }

  async function onTest() {
    if (!template) return;
    setTesting(true);
    try {
      const res = await fetch(`${API}/broadcasts/test`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          template_id: template.id,
          variables,
          ...(testContact ? { contact_id: testContact.id } : { phone: testSearch }),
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
    const count = contactCount(recipientCount);
    const when = scheduledDate?.toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
    const confirmed = await confirmAction(
      when ? `Schedule for ${count}?` : `Send to ${count} now?`,
      `“${name.trim()}” sends ${template.name} ${when ? `on ${when}` : "right away"}.`,
      when ? "Schedule" : "Send now",
    );
    if (!confirmed) return;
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
            ? uploadIds.length === 1
              ? { upload_id: uploadIds[0] }
              : { upload_ids: uploadIds }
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
        subtitle="Send one approved WhatsApp message to a list of people."
      />
      <div className="grid items-start gap-4 lg:grid-cols-[1fr_var(--preview-w)]" style={preview.gridStyle}>
      <div className="flex min-w-0 flex-col gap-4">
      <Step
        n={1}
        title="Name and recipients"
        sub="Name this campaign and choose who gets it."
        open={openStep === 1}
        done={!todoWho.length}
        summary={todoWho.length ? `To continue: ${todoWho.join(", ")}.` : `${name.trim()} · ${audience === "upload" ? `${chosenUploads.length === 1 ? chosenUploads[0].file_name : `${chosenUploads.length} files`} · ` : ""}${contactCount(recipientCount)}`}
        alwaysEditable
        onEdit={() => setOpenStep(1)}
      >
        <div className="grid gap-5">
        <div className="grid gap-1.5">
          <Label htmlFor="broadcast-name" className="flex items-center gap-1.5">
            <TagIcon aria-hidden="true" className="size-3.5 text-[#C2410C]" />
            Campaign Name
          </Label>
          <Input
            id="broadcast-name"
            value={name}
            placeholder="Diwali sale — existing customers"
            onChange={(e) => setName(e.target.value)}
          />
          <p className={`m-0 ${hintCls}`}>For your records only. Recipients never see it.</p>
        </div>

        <div className="grid gap-2">
          <Label className="flex items-center gap-1.5">
            <UsersIcon aria-hidden="true" className="size-3.5 text-[#C2410C]" />
            Send to
          </Label>
          {audience === "selected" ? (
            <ChosenRow
              Icon={UsersIcon}
              title={`${contactCount(pickedIds.length)} selected`}
              sub="Chosen on your CRM page"
              action="Use a file instead"
              onAction={() => setAudience("upload")}
            />
          ) : (
            <>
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
                      void loadUploads().then(() => setUploadIds((ids) => [...ids, String(u.id)]));
                      setImporting(null);
                    }}
                  />
                  <Button type="button" variant="ghost" size="sm" className="self-start" onClick={() => setImporting(null)}>
                    Cancel
                  </Button>
                </div>
              ) : uploads.length ? (
                <div className="flex flex-wrap items-center gap-2">
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button id="broadcast-file" type="button" variant="outline" className="min-w-0 flex-1 justify-between font-normal sm:min-w-72">
                        <span className="flex min-w-0 items-center gap-2">
                          <FileIcon aria-hidden="true" className="size-4 flex-none text-[#C2410C]" />
                          <span className={`truncate ${chosenUploads.length ? "" : "text-muted-foreground"}`}>
                            {chosenUploads.length === 0
                              ? "Choose contact files"
                              : chosenUploads.length === 1
                                ? chosenUploads[0].file_name
                                : `${chosenUploads.length} files chosen`}
                          </span>
                        </span>
                        <ChevronDownIcon aria-hidden="true" className="size-4 flex-none text-muted-foreground" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="start" className="max-h-72 w-(--radix-dropdown-menu-trigger-width) rounded-xl p-1">
                      {uploads.map((u) => (
                        <DropdownMenuCheckboxItem
                          key={u.id}
                          checked={uploadIds.includes(String(u.id))}
                          disabled={u.status !== "DONE"}
                          onSelect={(e) => e.preventDefault()}
                          onCheckedChange={(on) => setUploadIds((ids) => (on ? [...ids, String(u.id)] : ids.filter((id) => id !== String(u.id))))}
                          className="rounded-lg py-2 pl-2.5"
                        >
                          <span className="flex min-w-0 flex-1 items-center gap-2">
                            <FileIcon aria-hidden="true" className="size-4 flex-none text-[#C2410C]" />
                            <span className="truncate font-medium">{u.file_name}</span>
                          </span>
                          <span className="flex-none text-xs text-muted-foreground">
                            {u.status === "DONE"
                              ? fileSummary(u)
                              : u.rows_total
                                ? `Importing, ${Math.floor((100 * u.rows_done) / u.rows_total)}%`
                                : "Still uploading"}
                          </span>
                        </DropdownMenuCheckboxItem>
                      ))}
                    </DropdownMenuContent>
                  </DropdownMenu>
                  <Button type="button" variant="outline" onClick={() => filePicker.current?.click()}>
                    <UploadIcon aria-hidden="true" />
                    Upload a new file
                  </Button>
                </div>
              ) : (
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
                  <span className="text-[14px] font-semibold text-[var(--op-ink)]">Upload your contact file</span>
                  <span className={hintCls}>Drop a CSV or Excel file here, or click to choose one.</span>
                </button>
              )}
            </>
          )}
          {recipientCount ? (
            <p className="m-0 flex items-center gap-2 rounded-xl bg-[var(--op-peach-2)] px-3 py-2 text-[13px] font-medium text-[var(--op-ink)]">
              <UsersIcon aria-hidden="true" className="size-4 flex-none text-[#C2410C]" />
              <span>
                {chosenUploads.length > 1 ? "Up to " : ""}{contactCount(recipientCount)} will each get one message.{" "}
                <span className="font-normal text-[var(--op-muted)]">
                  {chosenUploads.length > 1 ? "Anyone in more than one file gets it once. " : ""}People who opted out are skipped.
                </span>
              </span>
            </p>
          ) : (
            <p className={`m-0 ${hintCls}`}>Pick one or more files above. Each number gets one message, and people who opted out are skipped.</p>
          )}
        </div>
        </div>

        {overAllowance && available != null ? (
          <div className="grid gap-2 rounded-xl bg-[var(--op-warn-bg)] p-3.5 text-sm shadow-[inset_0_0_0_1px_var(--op-warn-line)]">
            <p className="m-0 font-medium">
              Meta&rsquo;s daily limit only has room for {available.toLocaleString()} of these{" "}
              {recipientCount.toLocaleString()} contacts right now. What should happen?
            </p>
            <label className="flex items-start gap-2">
              <input
                type="radio"
                name="on-limit"
                className="mt-1 accent-[#C2410C]"
                checked={onLimit === "wait"}
                disabled={overDailyLimit}
                onChange={() => setOnLimit("wait")}
              />
              <span>
                {overDailyLimit
                  ? `Wait for room: not possible, ${recipientCount.toLocaleString()} is more than Meta allows in any 24 hours (${allowance?.limit?.toLocaleString()}).`
                  : "Wait until there's room for everyone, then send them all. Checks every hour."}
              </span>
            </label>
            <label className="flex items-start gap-2">
              <input
                type="radio"
                name="on-limit"
                className="mt-1 accent-[#C2410C]"
                checked={onLimit === "skip"}
                disabled={available === 0}
                onChange={() => setOnLimit("skip")}
              />
              <span>
                Send to the first {available.toLocaleString()} now and skip the rest. Skipped
                numbers show in the report.
                {available === 0 ? " (Nothing is left today.)" : ""}
              </span>
            </label>
          </div>
        ) : null}
        {recipientCount > LARGE_SEND ? (
          <Note>
            Large send. Meta&rsquo;s limits may hold some of these back; the campaign keeps retrying the rest by itself.
          </Note>
        ) : null}

        <div className="flex flex-wrap items-center justify-end gap-3">
          {todoWho.length ? <p className={`m-0 min-w-52 flex-1 ${hintCls}`}>To continue: {todoWho.join(", ")}.</p> : null}
          <Button type="button" disabled={todoWho.length > 0} onClick={() => setOpenStep(2)}>Continue to message</Button>
        </div>
      </Step>

      <Step
        n={2}
        title="Message"
        sub="Choose an approved template and fill in any blanks."
        open={openStep === 2}
        done={!todoMessage.length}
        summary={template?.name ?? ""}
        onEdit={() => setOpenStep(2)}
      >
        {loadError ? <p className="m-0 text-sm text-destructive">{loadError}</p> : null}

        <div className="grid gap-2">
          <Label htmlFor="broadcast-template">Template</Label>
          {templates.length ? (
            <Select value={templateId} onValueChange={pickTemplate}>
              <SelectTrigger id="broadcast-template" className="w-full sm:max-w-md">
                <SelectValue placeholder="Choose a template" />
              </SelectTrigger>
              <SelectContent position="popper" className={DROPDOWN}>
                {templates.map((t) => (
                  <SelectItem key={t.id} value={String(t.id)} disabled={!t.sendable} className={DROPDOWN_ROW}>
                    <span className="truncate font-medium">{t.name}</span>
                    <span className="flex-none text-xs text-muted-foreground">
                      {t.sendable ? `${titleCase(t.category)} · ${t.language}` : "Can't be sent"}
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : !templatesLoaded ? (
            <p className="m-0 text-sm text-muted-foreground">Loading templates…</p>
          ) : loadError ? null : (
            <Note>
              No approved templates yet.{" "}
              <Link className="underline" to="/dashboard/templates">
                Go to Templates
              </Link>{" "}
              to create one or check its status.
            </Note>
          )}
        </div>

        {required?.header.media ? (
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
              <Button
                type="button"
                variant="outline"
                className="justify-self-start"
                disabled={uploadingMedia || sending || testing}
                onClick={() => mediaPicker.current?.click()}
              >
                <UploadIcon aria-hidden="true" />
                {uploadingMedia ? "Uploading…" : `Upload ${mediaKind}`}
              </Button>
            )}
            {MEDIA_SIZE_NOTE[required.header.format ?? ""] && !header.media_id ? (
              <p className={`m-0 ${hintCls}`}>{MEDIA_SIZE_NOTE[required.header.format ?? ""]}</p>
            ) : null}
            {mediaError ? (
              <p role="alert" className="m-0 text-xs text-destructive">
                {mediaError} The preview shows your file, but it can&rsquo;t be sent until the upload works.
              </p>
            ) : (
              <p className={`m-0 ${hintCls}`}>The preview shows the template&rsquo;s sample until you add yours.</p>
            )}
          </div>
        ) : null}

        {required?.header.location ? (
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
            <p className={`m-0 ${hintCls}`}>The same pin is sent to every recipient.</p>
          </div>
        ) : null}

        {hasPerContactValues ? (
          <div className="grid gap-4">
            <div>
              <p className="m-0 text-sm font-medium">Fill in the blanks</p>
              <p className={`m-0 mt-0.5 ${hintCls}`}>Use a contact&rsquo;s details to personalise it, or type the same text for everyone.</p>
            </div>
            {required?.header.tokens.map((token) => (
              <VariableInput
                key={`h-${token}`}
                label={`Title {{${token}}}`}
                value={header[token] ?? ""}
                fields={fields}
                onChange={(next) => setHeader((h) => ({ ...h, [token]: next }))}
              />
            ))}
            {required?.body.tokens.map((token) => (
              <VariableInput
                key={`b-${token}`}
                label={`Message {{${token}}}`}
                value={body[token] ?? ""}
                fields={fields}
                onChange={(next) => setBody((b) => ({ ...b, [token]: next }))}
              />
            ))}
            {required?.buttons.map((button) => (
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

        {marketing ? (
          <label className="flex items-start gap-2 text-sm">
            <Checkbox
              checked={consent}
              onCheckedChange={(checked) => setConsent(checked === true)}
            />
            <span>
              These contacts agreed to get marketing messages from us on WhatsApp.<Required />
              <span className={`block ${hintCls}`}>
                Meta requires this. Messaging people who didn&rsquo;t agree can get your number blocked.
              </span>
            </span>
          </label>
        ) : null}

        {marketing ? (
          <div className="flex items-center justify-between gap-3 rounded-xl border border-[var(--op-line)] px-3.5 py-3">
            <span className="min-w-0">
              <span className="block text-sm font-medium">Do you want to retry after 24 hours?</span>
              <span className={`block ${hintCls}`}>
                If Meta holds a message back because someone has had a lot of them, they get it once more a day later.
              </span>
            </span>
            <Switch on={retryHeldBack} label="Retry after 24 hours" onChange={setRetryHeldBack} />
          </div>
        ) : null}
      </Step>

      {openStep === 2 ? (
        <div className="flex flex-col gap-3">
          {sendLater ? (
            <div className={`${card} grid gap-2 p-4`}>
              <Label>Send on</Label>
              <div className="flex flex-wrap gap-2">
                <Select value={scheduleDay} onValueChange={pickDay}>
                  <SelectTrigger aria-label="Day to send" className="w-full sm:w-52">
                    <SelectValue placeholder="Choose a day" />
                  </SelectTrigger>
                  <SelectContent position="popper" className={DROPDOWN}>
                    {dayOptions(new Date(), scheduleLimit).map((d) => (
                      <SelectItem key={d.value} value={d.value} className={DROPDOWN_ROW}>{d.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {[
                  { label: "Hour", value: String(schedHour % 12 || 12), options: HOURS_12, pick: (v: string) => setTimeParts((Number(v) % 12) + (schedHour >= 12 ? 12 : 0), schedMinute) },
                  { label: "Minute", value: pad2(schedMinute), options: MINUTES, pick: (v: string) => setTimeParts(schedHour, Number(v)) },
                  { label: "AM or PM", value: schedHour >= 12 ? "PM" : "AM", options: ["AM", "PM"], pick: (v: string) => setTimeParts((schedHour % 12) + (v === "PM" ? 12 : 0), schedMinute) },
                ].map((part) => (
                  <Select key={part.label} value={part.value} onValueChange={part.pick}>
                    <SelectTrigger aria-label={part.label} className="w-20">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent position="popper" className={DROPDOWN}>
                      {part.options.map((o) => (
                        <SelectItem key={o} value={o} className={DROPDOWN_ROW}>{o}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                ))}
              </div>
              <p className={`m-0 ${hintCls}`}>
                Your local time. You can cancel it until it starts.
                {hasMedia ? ` Up to ${MEDIA_DAYS_AHEAD} days ahead, because Meta deletes uploaded files after 30 days.` : ""}
              </p>
            </div>
          ) : null}
          <div className="flex flex-wrap items-center justify-end gap-3">
            {blocked ? (
              <p className={`m-0 min-w-52 flex-1 ${hintCls}`}>To send: {[...todoWho, ...todoMessage, ...todoSend].join(", ")}.</p>
            ) : null}
            <Link to="/dashboard/broadcasts" className="px-1 text-[13px] font-semibold text-[var(--op-muted)] no-underline hover:text-[var(--op-ink)]">Cancel</Link>
            <Button type="button" variant="outline" className="h-12 px-5 text-sm" onClick={() => (sendLater ? setSendLater(false) : startScheduling())}>
              {sendLater ? "Send now instead" : "Schedule for later"}
            </Button>
            <Button onClick={onSend} disabled={blocked || sending} className="h-12 px-8 text-[15px] font-semibold">
              {sending ? "Starting…" : `${sendLater ? "Schedule for" : "Send to"} ${contactCount(recipientCount)}`}
            </Button>
          </div>
        </div>
      ) : null}

      </div>

      {/* The preview stays in view while the form scrolls; on phones it sits above the form. */}
      <aside className="order-first lg:sticky lg:top-4 lg:order-none">
        {preview.handle}
        <div className={`${card} p-5`}>
          <p className="m-0 mb-3 text-sm font-medium">Preview</p>
          {template ? (
            <TemplatePreview components={template.components} values={previewValues} inbox />
          ) : (
            <p className={`m-0 ${hintCls}`}>Your message shows here once you choose a template.</p>
          )}
          {template ? (
            <div className="mt-3">
              <Extra title="Send a test first" hint="See it on one phone before everyone gets it." filled={!!testContact}>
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
                {todoMessage.length && !uploadingMedia ? <p className={`m-0 ${hintCls}`}>Finish the message first.</p> : null}
                <Button
                  type="button"
                  variant="outline"
                  className="self-start"
                  onClick={onTest}
                  disabled={testing || uploadingMedia}
                >
                  {testing ? "Sending test…" : "Send test"}
                </Button>
              </Extra>
            </div>
          ) : null}
        </div>
      </aside>
      </div>
    </div>
  );
}
