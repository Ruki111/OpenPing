import { Link, createFileRoute, useNavigate } from "@tanstack/react-router";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, Check, CheckCheck, ChevronDown, CircleAlert, Clock, Download, ExternalLink, FileText, LoaderCircle, Mail, MapPin, Megaphone, MessageCircle, Paperclip, Phone, Reply, Search, Send, X } from "lucide-react";
import { Dialog, Popover } from "radix-ui";
import { API } from "@/lib/api";
import { connectInboxLive, type InboxLiveState } from "@/lib/inbox-live";
import type { TemplateComponents } from "@/lib/template-preview";
import { Avatar, Skeleton, SkeletonRows, Soon, confirmAction } from "@/components/op";
import { TemplatePreview } from "@/components/template-preview";

export const Route = createFileRoute("/dashboard/inbox/")({
  // ?c=<conversation id> opens that chat, e.g. from Message on the Contacts page.
  validateSearch: (search: Record<string, unknown>): { c?: string } => ({ c: typeof search.c === "string" ? search.c : undefined }),
  component: Inbox,
});

type Conversation = {
  id: string; contact_id: string | null; phone: string | null; profile_name: string;
  preview?: string | null; content_unavailable?: boolean; last_activity_at?: string | null; last_inbound_at?: string | null; unread_count: number; revision: number; read_seq: number; can_reply: boolean;
  replies_enabled: boolean; media_enabled: boolean; reactions_enabled: boolean;
};
type Message = {
  id: string; seq: number; direction: "IN" | "OUT"; created_at: string; provider_at: string | null;
  wamid: string | null; state: string | null;
  content: { type: string; text: string; reply_to?: string; raw?: Record<string, unknown>; request?: Record<string, unknown>;
    // A template or buttons message: the parts WhatsApp shows around the body.
    parts?: { header?: string; footer?: string; buttons?: string[] } };
  event?: { error?: unknown; response?: { error?: unknown } };
  resent?: boolean;
  resendable?: boolean;
  media?: Media;
  quote?: { text: string };
  reaction?: { emoji: string };
};
// A broadcast template sent to this contact; it lives in the broadcast's history, not the thread.
// `url` is set for a file Meta hosts publicly (a template's sample); the rest are served by /inbox/media.
type Media = { id?: string; url?: string; kind: string; state: string; filename: string; size?: number | null };
type BroadcastMessage = { broadcast_id: string; name: string | null; text: string; media: Media | null; sent_at: string; state: string };
type Thread = { conversation: Conversation; messages: Message[]; broadcasts: BroadcastMessage[]; revision: number; through_seq: number; before_seq: number | null };
// From GET /broadcasts/templates: the API derives which values each template needs.
type Template = {
  id: string; name: string; language: string; category: string; sendable: boolean; reason: string | null;
  components: TemplateComponents | null;
  variables: { header: { tokens: string[]; media: boolean; location: boolean }; body: { tokens: string[] }; buttons: { index: number; label: string }[] };
};
type Values = { header: Record<string, string>; body: Record<string, string>; buttons: Record<string, string> };
const NO_VALUES: Values = { header: {}, body: {}, buttons: {} };
const INBOX_CHANGED = "openping:inbox-changed";

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { credentials: "include", ...init });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The request failed. Please retry.");
  return data;
}
const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
function merge(old: Message[], fresh: Message[]) {
  const items = new Map(old.map((m) => [m.id, m]));
  fresh.forEach((m) => items.set(m.id, m));
  return [...items.values()].sort((a, b) => a.seq - b.seq);
}
// Broadcasts slotted between messages by time; older than the loaded page waits for "Earlier messages".
function withBroadcasts({ messages, broadcasts, before_seq }: Thread): (Message | BroadcastMessage)[] {
  const at = (m: Message) => new Date(m.provider_at ?? m.created_at).getTime();
  const shown = broadcasts
    .filter((b) => before_seq === null || !messages.length || new Date(b.sent_at).getTime() >= at(messages[0]))
    .sort((a, b) => a.sent_at.localeCompare(b.sent_at));
  // A reaction arrives as its own message but already shows as a chip on the message it targets;
  // keep the standalone bubble only when that target isn't in the loaded thread.
  const loaded = new Set(messages.map((m) => m.wamid));
  const target = (m: Message) => (m.content.raw?.reaction as { message_id?: string } | undefined)?.message_id;
  const items: (Message | BroadcastMessage)[] = [];
  for (const m of messages) {
    if (m.content.type === "reaction" && loaded.has(target(m) ?? null)) continue;
    while (shown.length && new Date(shown[0].sent_at).getTime() <= at(m)) items.push(shown.shift()!);
    items.push(m);
  }
  return [...items, ...shown];
}
// WhatsApp's ticks: one sent, two delivered, two bright read; a clock until Meta confirms.
function Delivery({ state }: { state: string | null }) {
  const label = state?.toLowerCase().replaceAll("_", " ") ?? "sending";
  const icon = state === "READ" ? <CheckCheck size={15} className="text-[var(--wa-read)]" />
    : state === "DELIVERED" ? <CheckCheck size={15} className="opacity-70" />
    : state === "SENT" ? <Check size={15} />
    : state === "FAILED" || state === "UNKNOWN" ? <CircleAlert size={13} className="text-amber-600 dark:text-amber-400" />
    : <Clock size={12} />;
  return <span role="img" aria-label={label} title={label} className="flex">{icon}</span>;
}
function Attachment({ media }: { media: Media }) {
  const [error, setError] = useState("");
  const url = media.url ?? `${API}/inbox/media/${media.id}`;
  if (media.state !== "READY") return <div className="text-xs text-muted-foreground"><p>Attachment: {media.state.toLowerCase()}</p>{media.state === "FAILED" && <button className="underline" onClick={() => { void api(`/inbox/media/${media.id}/retry`, { method: "POST" }).catch((e: Error) => setError(e.message)); }}>Retry download</button>}{error && <p role="alert">{error}</p>}</div>;
  if (media.kind === "sticker") return <img src={url} alt="Sticker" className="block max-h-40 max-w-40 rounded-lg" loading="lazy" />;
  if (media.kind === "document") return <FileCard url={url} name={media.filename} size={media.size} />;
  if (media.kind === "image") return <ImageViewer url={url} name={media.filename} />;
  return <div>
    {media.kind === "audio" && <audio controls src={url} className="max-w-full" />}
    {media.kind === "video" && <video controls src={url} className="max-h-64 max-w-full rounded" preload="metadata" />}
    <a href={url} target="_blank" rel="noreferrer" className="block px-1 pt-1 text-xs underline">Download {media.filename}</a>
  </div>;
}

// What a message's bubble says. Meta labels a captionless file with its name or kind, and the
// attachment already shows that, so only a real caption stays.
function bubbleText(m: Message) {
  const { type, text } = m.content;
  if (m.media?.state !== "READY") return text || `[${type}]`;
  if (m.media.kind === "sticker" || text === m.media.filename || text.toLowerCase() === m.media.kind) return "";
  return text;
}

function fileSize(bytes?: number | null) {
  if (!bytes) return "";
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function FileCard({ url, name, size }: { url: string; name: string; size?: number | null }) {
  const ext = /\.([a-z0-9]{1,8})$/i.exec(name)?.[1].toUpperCase();
  return <a href={url} download={name} aria-label={`Download ${name}`} className="flex w-[280px] max-w-full items-center gap-3 rounded-md bg-[var(--wa-code)] p-2.5 text-current no-underline hover:opacity-85">
    <span className="flex size-10 flex-none items-center justify-center rounded-lg bg-[var(--wa-code)]"><FileText size={20} /></span>
    <span className="min-w-0 flex-1">
      <span className="block truncate text-[13.5px] font-semibold">{name}</span>
      <span className="block text-xs opacity-75">{[ext, fileSize(size)].filter(Boolean).join(" · ") || "File"}</span>
    </span>
    <Download size={18} className="flex-none opacity-80" />
  </a>;
}

type SharedContact = {
  name?: { formatted_name?: string; first_name?: string };
  org?: { company?: string };
  phones?: { phone?: string; wa_id?: string; type?: string }[];
  emails?: { email?: string }[];
};

function ContactCards({ contacts }: { contacts: SharedContact[] }) {
  const row = "flex items-center gap-2 text-[13px] text-current no-underline hover:underline";
  return <div className="flex w-[280px] max-w-full flex-col gap-3">
    {contacts.map((c, i) => {
      const name = c.name?.formatted_name || c.name?.first_name || "Contact";
      return <div key={i} className="flex flex-col gap-2">
        <div className="flex items-center gap-3">
          <Avatar name={name} size={40} />
          <div className="min-w-0 flex-1">
            <div className="truncate text-[14px] font-semibold">{name}</div>
            <div className="truncate text-xs opacity-75">{c.org?.company || "Shared contact"}</div>
          </div>
        </div>
        {c.phones?.map((p, j) => p.phone && <a key={j} href={`tel:${p.phone.replace(/[^\d+]/g, "")}`} className={row}><Phone size={14} className="flex-none opacity-75" /><span className="truncate">{p.phone}</span></a>)}
        {c.emails?.map((e, j) => e.email && <a key={j} href={`mailto:${encodeURIComponent(e.email)}`} className={row}><Mail size={14} className="flex-none opacity-75" /><span className="truncate">{e.email}</span></a>)}
      </div>;
    })}
  </div>;
}

// WhatsApp's API doesn't deliver these (polls, for one): it only says one arrived, never what it held.
const UNSUPPORTED: Record<string, string> = { poll_creation: "Poll" };

function UnsupportedNote({ raw }: { raw?: Record<string, unknown> }) {
  const kind = (raw?.unsupported as { type?: string } | undefined)?.type;
  const label = kind ? UNSUPPORTED[kind] ?? pretty(kind) : "This message";
  return <div className="flex max-w-[280px] items-start gap-2.5">
    <CircleAlert size={18} className="mt-0.5 flex-none opacity-75" />
    <div className="min-w-0">
      <div className="text-[13.5px] font-semibold">{label} can't be shown here</div>
      <div className="text-xs opacity-75">WhatsApp doesn't share this message type with apps. Check it on the phone, or ask them to send it as text.</div>
    </div>
  </div>;
}

type Place = { latitude?: number; longitude?: number; name?: string; address?: string; url?: string };

// The OpenStreetMap tiles around a point, as a static map W x H pixels wide centred on it.
const MAP_W = 280, MAP_H = 160, MAP_ZOOM = 15;
function mapTiles(lat: number, lng: number) {
  const world = 256 * 2 ** MAP_ZOOM, r = (lat * Math.PI) / 180;
  const left = ((lng + 180) / 360) * world - MAP_W / 2;
  const top = ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * world - MAP_H / 2;
  const tiles: { key: string; src: string; x: number; y: number }[] = [];
  for (let tx = Math.floor(left / 256); tx * 256 < left + MAP_W; tx++)
    for (let ty = Math.floor(top / 256); ty * 256 < top + MAP_H; ty++)
      tiles.push({ key: `${tx}-${ty}`, src: `https://tile.openstreetmap.org/${MAP_ZOOM}/${tx}/${ty}.png`, x: tx * 256 - left, y: ty * 256 - top });
  return tiles;
}

// A shared location: a map of the spot with the place, and a link out to Google Maps.
function LocationCard({ location: { latitude: lat, longitude: lng, name, address, url } }: { location: Place }) {
  if (typeof lat !== "number" || typeof lng !== "number") return <p className="m-0">Location unavailable</p>;
  const open = `https://www.google.com/maps/search/?api=1&query=${lat},${lng}`;
  return <div className="flex w-[280px] max-w-full flex-col gap-2 pb-1">
    <a href={open} target="_blank" rel="noreferrer" aria-label="Open in Google Maps" className="relative block overflow-hidden rounded-md bg-[var(--wa-code)]" style={{ height: MAP_H }}>
      {mapTiles(lat, lng).map((t) => <img key={t.key} src={t.src} alt="" loading="lazy" draggable={false} className="absolute size-64 max-w-none" style={{ left: `calc(50% + ${t.x - MAP_W / 2}px)`, top: t.y }} />)}
      <MapPin size={34} fill="#E2560F" strokeWidth={1.5} className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-full text-white drop-shadow-md" />
      <span className="absolute right-0 bottom-0 rounded-tl-md bg-white/80 px-1 text-[9px] text-[#333]">© OpenStreetMap</span>
    </a>
    <div className="flex items-start gap-2 px-1.5">
      <MapPin size={16} className="mt-0.5 flex-none opacity-80" />
      <div className="min-w-0 flex-1">
        <div className="truncate text-[13.5px] font-semibold">{name || "Shared location"}</div>
        <div className="text-xs opacity-75">{address || `${lat.toFixed(5)}, ${lng.toFixed(5)}`}</div>
        {url && /^https?:\/\//i.test(url) && <a href={url} target="_blank" rel="noreferrer" className="block truncate text-xs underline opacity-75">{url}</a>}
      </div>
    </div>
    <a href={open} target="_blank" rel="noreferrer" className="mx-1.5 flex min-h-8 items-center justify-center gap-1.5 rounded-full bg-[var(--wa-code)] text-xs font-semibold text-current no-underline hover:opacity-85"><ExternalLink size={13} />Open in Google Maps</a>
  </div>;
}

// Click a thumbnail for a full-screen view; Esc, the backdrop or X closes it.
function ImageViewer({ url, name }: { url: string; name: string }) {
  const icon = "flex size-10 cursor-pointer items-center justify-center rounded-full border-0 bg-white/10 text-white no-underline hover:bg-white/20";
  return <Dialog.Root>
    <Dialog.Trigger className="block cursor-zoom-in border-0 bg-transparent p-0" aria-label={`Open ${name}`}>
      <img src={url} alt={name} className="block max-h-80 max-w-full rounded-md" loading="lazy" />
    </Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
      <Dialog.Content aria-describedby={undefined} className="op-app fixed inset-0 z-50 flex flex-col outline-none">
        <div className="flex items-center gap-2 px-4 py-3 text-white">
          <Dialog.Title className="m-0 min-w-0 flex-1 truncate text-sm font-medium">{name}</Dialog.Title>
          <a href={url} download={name} className={icon} aria-label="Download"><Download size={18} /></a>
          <Dialog.Close className={icon} aria-label="Close"><X size={20} /></Dialog.Close>
        </div>
        <Dialog.Close asChild>
          <div className="flex min-h-0 flex-1 items-center justify-center p-4 pt-0 sm:p-8 sm:pt-0">
            <img src={url} alt={name} onClick={(e) => e.stopPropagation()} className="max-h-full max-w-full rounded-lg object-contain shadow-2xl" />
          </div>
        </Dialog.Close>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

function Inbox() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [listCursor, setListCursor] = useState<string | null>(null);
  const [listLoaded, setListLoaded] = useState(false);
  const [query, setQuery] = useState("");
  const [onlyUnread, setOnlyUnread] = useState(false);
  const { c: initial } = Route.useSearch();
  const navigate = useNavigate();
  const [selected, setSelected] = useState<string | null>(initial ?? null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [listError, setListError] = useState("");
  const [threadError, setThreadError] = useState("");
  const [sendError, setSendError] = useState("");
  const [draft, setDraft] = useState("");
  const drafts = useRef(new Map<string, string>());
  const [sending, setSending] = useState(false);
  const [quote, setQuote] = useState<Message | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [values, setValues] = useState<Values>(NO_VALUES);
  const [asset, setAsset] = useState<{ id: string; kind: string; filename: string } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [pickTemplate, setPickTemplate] = useState(false);
  const threadRef = useRef<Thread | null>(null);
  const selectedRef = useRef(selected);
  const [liveState, setLiveState] = useState<InboxLiveState>("connecting");
  const liveRef = useRef(false);
  useEffect(() => { selectedRef.current = selected; threadRef.current = thread; }, [selected, thread]);
  const scroll = useRef<HTMLDivElement>(null);
  const [atBottom, setAtBottom] = useState(true);

  useEffect(() => connectInboxLive(API,
    () => window.dispatchEvent(new Event(INBOX_CHANGED)),
    (state) => {
      const wasLive = liveRef.current;
      liveRef.current = state === "live";
      setLiveState(state);
      if (wasLive && !liveRef.current) window.dispatchEvent(new Event(INBOX_CHANGED));
    },
  ), []);

  const loadList = useCallback(async (cursor?: string) => {
    const data = await api<{ conversations: Conversation[]; next_cursor: string | null }>(
      `/inbox/conversations?q=${encodeURIComponent(query)}&unread=${onlyUnread}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
    setConversations((old) => cursor ? [...old, ...data.conversations.filter((c) => !old.some((x) => x.id === c.id))] : data.conversations);
    setListCursor(data.next_cursor);
    setListError("");
    setListLoaded(true);
  }, [query, onlyUnread]);

  useEffect(() => {
    let stopped = false, active = false, dirty = false, urgent = false, failures = 0;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      urgent = false;
      if (stopped || document.hidden || active) return;
      active = true;
      dirty = false;
      try { await loadList(); failures = 0; } catch (e) { if (!stopped) setListError((e as Error).message); failures++; }
      finally {
        active = false;
        urgent = dirty;
        if (!stopped) timer = setTimeout(refresh, dirty ? 100 : Math.min(60000, (liveRef.current ? 60000 : 10000) * 2 ** failures) + Math.random() * 500);
      }
    }
    const resume = () => {
      dirty = true;
      if (!active && !urgent) { urgent = true; clearTimeout(timer); timer = setTimeout(refresh, 100); }
    };
    timer = setTimeout(refresh, 200);
    document.addEventListener("visibilitychange", resume); window.addEventListener("online", resume);
    window.addEventListener(INBOX_CHANGED, resume);
    return () => { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", resume); window.removeEventListener("online", resume); window.removeEventListener(INBOX_CHANGED, resume); };
  }, [loadList]);

  useEffect(() => {
    if (!selected) return;
    let stopped = false, active = false, dirty = false, urgent = false, failures = 0;
    let timer: ReturnType<typeof setTimeout>;
    const cid = selected;
    threadRef.current = null;
    async function refresh() {
      urgent = false;
      if (stopped || document.hidden || active) return;
      active = true;
      dirty = false;
      try {
        // Reload the latest page and keep any older pages already scrolled in.
        const data = await api<Thread>(`/inbox/conversations/${cid}/messages`);
        if (stopped || selectedRef.current !== cid) return;
        const current = threadRef.current;
        const nearBottom = !scroll.current || scroll.current.scrollHeight - scroll.current.scrollTop - scroll.current.clientHeight < 120;
        // ponytail: a status change on a message older than the latest page shows after reopening the conversation.
        const joined = current && current.conversation.id === cid && (data.before_seq === null || (data.messages[0]?.seq ?? 0) <= current.through_seq + 1);
        const updated = joined ? { ...data, messages: merge(current.messages, data.messages), before_seq: current.before_seq } : data;
        threadRef.current = updated; setThread(updated);
        if (!joined || nearBottom) requestAnimationFrame(() => scroll.current?.scrollTo({ top: scroll.current.scrollHeight }));
        failures = 0; setThreadError("");
      } catch (e) { if (!stopped) setThreadError((e as Error).message); failures++; }
      finally {
        active = false;
        urgent = dirty;
        if (!stopped) timer = setTimeout(refresh, dirty ? 100 : Math.min(60000, (liveRef.current ? 60000 : 3000) * 2 ** failures) + Math.random() * 200);
      }
    }
    const resume = () => {
      dirty = true;
      if (!active && !urgent) { urgent = true; clearTimeout(timer); timer = setTimeout(refresh, 100); }
    };
    void refresh();
    document.addEventListener("visibilitychange", resume); window.addEventListener("online", resume); window.addEventListener("focus", resume);
    window.addEventListener(INBOX_CHANGED, resume);
    return () => { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", resume); window.removeEventListener("online", resume); window.removeEventListener("focus", resume); window.removeEventListener(INBOX_CHANGED, resume); };
  }, [selected]);

  useEffect(() => {
    void api<{ templates: Template[] }>("/broadcasts/templates").then((d) => setTemplates(d.templates)).catch(() => {});
  }, []);

  function selectConversation(cid: string | null) {
    selectedRef.current = cid;
    threadRef.current = null;
    setThread(null); setThreadError(""); setSendError(""); setQuote(null); setAsset(null); setTemplateId(""); setValues(NO_VALUES); setPickTemplate(false); setAtBottom(true);
    setDraft(cid ? drafts.current.get(cid) ?? "" : "");
    setSelected(cid);
  }

  // A ?c= link (top-bar search, Message button) switches like a click, then leaves the URL so the same link works again.
  useEffect(() => {
    if (!initial) return;
    if (initial !== selectedRef.current) selectConversation(initial);
    void navigate({ to: "/dashboard/inbox", search: {}, replace: true });
  }, [initial, navigate]);

  async function markRead() {
    const current = threadRef.current;
    if (!current || document.hidden || !scroll.current || scroll.current.scrollHeight - scroll.current.scrollTop - scroll.current.clientHeight > 80) return;
    if (current.through_seq <= current.conversation.read_seq) return;
    try {
      const c = await api<Conversation>(`/inbox/conversations/${current.conversation.id}/read`, json({ through_seq: current.through_seq }));
      if (selectedRef.current === c.id) setThread((t) => t ? { ...t, conversation: { ...t.conversation, read_seq: c.read_seq, unread_count: c.unread_count } } : t);
      setConversations((old) => old.map((row) => row.id === c.id ? { ...row, unread_count: c.unread_count } : row));
    } catch (e) { setThreadError((e as Error).message); }
  }
  useEffect(() => {
    const timer = setTimeout(() => { void markRead(); }, 250);
    return () => clearTimeout(timer);
  }, [thread?.through_seq, selected]);

  async function submit(resend?: Message, reaction?: string) {
    if (!selected || sending) return;
    const cid = selected;
    setSending(true); setSendError("");
    try {
      const body: Record<string, unknown> = reaction !== undefined
        ? { type: "reaction", reply_to: resend?.id, emoji: reaction }
        : resend ? { ...resend.content.request, resend_of: resend.id }
        : templateId ? { type: "template", template_id: templateId, variables: values, reply_to: quote?.id }
        : asset ? { type: asset.kind, asset_id: asset.id, text: draft, reply_to: quote?.id }
        : { type: "text", text: draft, reply_to: quote?.id };
      // A FAILED reply never reached Meta, so only UNKNOWN carries duplicate risk.
      if (resend && reaction === undefined) body.confirm_duplicate_risk = resend.state === "UNKNOWN";
      await api(`/inbox/conversations/${cid}/messages`, json(body));
      // Resends and reactions don't come from the composer, so the agent's draft stays.
      if (!resend) {
        drafts.current.delete(cid);
        if (selectedRef.current === cid) { setDraft(""); setQuote(null); setAsset(null); setTemplateId(""); setValues(NO_VALUES); setPickTemplate(false); }
      }
      window.dispatchEvent(new Event(INBOX_CHANGED));
    } catch (e) {
      if (selectedRef.current === cid) setSendError((e as Error).message);
    } finally { setSending(false); }
  }

  async function attach(file: File) {
    if (!selected) return;
    const cid = selected;
    const kind = file.type === "image/webp" ? "sticker" : file.type.startsWith("image/") ? "image" : file.type.startsWith("audio/") ? "audio" : file.type.startsWith("video/") ? "video" : "document";
    const body = new FormData(); body.append("file", file);
    setUploading(true); setSendError("");
    try {
      const data = await api<{ id: string; kind: string; filename: string }>(`/inbox/media?kind=${kind}`, { method: "POST", body });
      if (selectedRef.current === cid) setAsset(data);
    } catch (e) { setSendError((e as Error).message); }
    finally { setUploading(false); }
  }

  const panel = "flex min-h-0 min-w-0 flex-col overflow-hidden rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)]";
  const c = thread?.conversation;
  const name = c ? c.profile_name || (c.phone ? `+${c.phone}` : "Conversation") : "";
  const view = (on: boolean) => `flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-[13px] font-semibold ${on ? "border-[var(--op-ink)] bg-[var(--op-solid)] text-white" : "border-[var(--op-line)] bg-[var(--op-card)] text-[var(--op-ink)]"}`;
  const template = templates.find((t) => String(t.id) === templateId);
  const templateReady = !!template && missingValues(template, values).length === 0;
  // Files only go with a free-form reply: not with a template, and not outside the 24-hour window.
  const attachOff = !thread?.conversation.can_reply || !!templateId;
  const canSend = thread && !sending && !uploading && thread.conversation.replies_enabled && thread.conversation.phone && (templateId ? templateReady : thread.conversation.can_reply && (draft.trim() || asset));

  return <div className="flex h-[calc(100dvh-150px)] min-h-[560px] gap-3 p-3.5 md:h-[calc(100dvh-88px)]">
    <section aria-label="Conversations" className={`${panel} ${selected ? "hidden lg:flex" : "flex"} w-full flex-none lg:w-[310px]`}>
      <div className="flex flex-col gap-3.5 px-[18px] pt-5 pb-2.5">
        <div className="flex items-center justify-between">
          <h1 className="op-display m-0 text-[28px] font-bold tracking-[0.013em]">Inbox</h1>
          <button type="button" aria-label="New conversation" aria-expanded={starting} onClick={() => setStarting((v) => !v)} className="flex size-[38px] cursor-pointer items-center justify-center rounded-full border-0 bg-[#C2410C]"><svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-card)" strokeWidth="2.2" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg></button>
        </div>
        {starting && <StartConversation onOpen={(contactId) => api<Conversation>("/inbox/conversations", json({ contact_id: contactId })).then((x) => { selectConversation(x.id); setStarting(false); void loadList(); })} />}
        <label className="flex min-h-9 items-center gap-2 rounded-full bg-[var(--op-field)] px-3 shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]"><Search className="size-[15px] text-[var(--op-muted)]" /><span className="sr-only">Search conversations</span><input type="search" placeholder="Search name or number" value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] outline-none" /></label>
        <div role="group" aria-label="Views" className="flex flex-wrap items-center gap-1.5">
          <button type="button" aria-pressed={!onlyUnread} onClick={() => setOnlyUnread(false)} className={view(!onlyUnread)}>All</button>
          <button type="button" aria-pressed={onlyUnread} onClick={() => setOnlyUnread(true)} className={view(onlyUnread)}>Unread</button>
          <span role="status" className="ml-auto flex items-center gap-1.5 text-xs text-[var(--op-muted)]"><span className={`size-2 rounded-full ${liveState === "live" ? "bg-[#22A04B]" : "bg-[var(--op-line-3)]"}`} />{liveState === "live" ? "Live" : liveState === "offline" ? "Offline" : liveState === "connecting" ? "Connecting…" : "Reconnecting…"}</span>
        </div>
      </div>
      {listError && <p role="alert" className="mx-[18px] my-1 text-sm text-destructive">{listError}</p>}
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pt-0.5 pb-3">
        {conversations.map((x) => { const label = x.profile_name || (x.phone ? `+${x.phone}` : "Phone-less customer"); return <button type="button" key={x.id} onClick={() => selectConversation(x.id)} className={`flex w-full cursor-pointer items-center gap-3 rounded-xl border-0 px-2.5 py-2.5 text-left text-[var(--op-ink)] ${selected === x.id ? "bg-[var(--op-chip)]" : "bg-transparent hover:bg-[var(--op-panel)]"}`}>
          <span className="relative flex-none" title={x.can_reply ? "Reply window open" : undefined}>
            <Avatar name={label} size={46} />
            {x.can_reply && <span className="absolute right-0 bottom-0 size-3 rounded-full border-2 border-[var(--op-card)] bg-[#22A04B] box-content" />}
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-[3px]">
            <span className="flex justify-between gap-2"><span className={`truncate text-sm ${x.unread_count ? "font-bold" : "font-semibold"}`}>{label}</span><span className={`flex-none text-xs ${x.unread_count ? "font-semibold text-[#C2410C]" : "text-[var(--op-muted)]"}`}>{when(x.last_activity_at)}</span></span>
            <span className="flex items-center justify-between gap-2"><span className={`truncate text-[13px] ${x.unread_count ? "font-medium text-[var(--op-ink)]" : "text-[var(--op-muted)]"}`}>{x.content_unavailable ? "History temporarily unavailable" : x.preview || (x.phone ? `+${x.phone}` : "Reply unavailable for this identity")}</span>
              {x.unread_count > 0 && <span className="flex h-5 min-w-5 flex-none items-center justify-center rounded-full bg-[#C2410C] px-1.5 text-[11px] font-bold text-white">{x.unread_count}</span>}</span>
          </span>
        </button>; })}
        {!conversations.length && !listError && !listLoaded && <div className="px-2.5"><SkeletonRows n={6} avatar={46} /></div>}
        {!conversations.length && !listError && listLoaded && <p className="p-6 text-center text-sm text-[var(--op-muted)]">{onlyUnread ? "No unread conversations." : "No conversations yet. Incoming messages will appear here."}</p>}
        {listCursor && <button type="button" className="mt-1 w-full cursor-pointer rounded-full border border-[var(--op-line)] bg-[var(--op-card)] py-2 text-[13px] font-semibold" onClick={() => { void loadList(listCursor).catch((e: Error) => setListError(e.message)); }}>Load more</button>}
      </div>
    </section>

    <section aria-label={c ? `Conversation with ${name}` : "Conversation"} className={`${panel} op-wa op-chat ${selected ? "flex" : "hidden lg:flex"} flex-1`}>
      {!selected ? <div className="m-auto flex max-w-xs flex-col items-center gap-3 p-6 text-center">
        <span className="flex size-16 items-center justify-center rounded-full bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]"><MessageCircle className="size-7 text-[#C2410C]" /></span>
        <h2 className="op-display m-0 text-xl font-semibold tracking-[-0.02em]">{conversations.reduce((n, x) => n + x.unread_count, 0) ? `${conversations.reduce((n, x) => n + x.unread_count, 0)} unread ${conversations.reduce((n, x) => n + x.unread_count, 0) === 1 ? "message" : "messages"}` : "You're all caught up"}</h2>
        <p className="m-0 text-[13px] text-[var(--op-muted)]">Pick a conversation on the left, or message one of your contacts.</p>
        <button type="button" onClick={() => setStarting(true)} className="mt-1 flex min-h-10 cursor-pointer items-center gap-2 rounded-full border-0 bg-[#C2410C] px-5 text-[13px] font-semibold text-white">Start a conversation</button>
      </div> : <>
        <header className="flex items-center justify-between gap-3 bg-[var(--wa-bar)] px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-3">
            <button type="button" aria-label="Back to conversations" className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] lg:hidden" onClick={() => selectConversation(null)}><svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="m15 6-6 6 6 6" /></svg></button>
            {c ? <Avatar name={name} size={44} /> : <Skeleton className="rounded-full" size={44} />}
            <div className="min-w-0">
              <div className="truncate text-base font-semibold tracking-[-0.01em]">{c ? name : <Skeleton className="my-1 h-4 w-40" />}</div>
              {c && <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--op-muted)]">{c.phone && <span>+{c.phone}</span>}<Session key={c.id} c={c} /></div>}
            </div>
          </div>
          {c?.contact_id && c.phone && <Link to="/dashboard/contacts" search={{ q: c.phone }} aria-label="View contact" className="flex min-h-[38px] flex-none items-center gap-2 rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] px-2.5 text-[13px] font-semibold text-[var(--op-ink)] no-underline sm:px-3.5"><svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M9.5 5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM3.5 19.5c.8-3.2 3.2-5 6-5s5.2 1.8 6 5" /></svg><span className="hidden sm:inline">View contact</span></Link>}
        </header>
        {threadError && <p role="alert" className="border-b border-[var(--op-line-2)] px-5 py-3 text-sm text-destructive">{threadError}</p>}
        <div ref={scroll} onScroll={(e) => { const el = e.currentTarget; setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 120); void markRead(); }} className="op-wa-wall flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-4 py-3 sm:px-[6%]" aria-live="polite">
          {!thread && !threadError && <LoaderCircle className="mx-auto animate-spin text-[var(--wa-send)]" aria-label="Loading conversation" />}
          {thread?.before_seq && <button type="button" className="mb-1.5 cursor-pointer self-center rounded-full border border-[var(--op-line)] bg-[var(--op-card)] px-3 py-1 text-xs font-semibold text-[var(--op-ink-3)]" onClick={() => {
            const cid = selected; void api<Thread>(`/inbox/conversations/${cid}/messages?before_seq=${thread.before_seq}`).then((d) => { if (selectedRef.current === cid) setThread((t) => t ? { ...t, messages: merge(d.messages, t.messages), before_seq: d.before_seq } : t); }).catch((e: Error) => setThreadError(e.message));
          }}>Earlier messages</button>}
          {thread && withRuns(withBroadcasts(thread)).map(({ item: m, newDay, first }) => <Fragment key={"broadcast_id" in m ? `b-${m.broadcast_id}` : m.id}>
            {newDay && <div className="my-2.5 self-center rounded-lg bg-[var(--wa-bubble)] px-3 py-1 text-[12.5px] text-[var(--wa-muted)] shadow-[0_1px_0.5px_rgba(11,20,26,0.13)]">{dayLabel(newDay)}</div>}
            {"broadcast_id" in m ? <article className={`${bubble(true, first)} ${first ? "mt-2" : ""} w-[330px] max-w-[85%] self-end px-2 py-1.5`}>
              <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold opacity-75"><Megaphone size={13} className="flex-none" /><span className="truncate">Campaign · {m.name ?? "Broadcast"}</span></div>
              {m.media && <div className="-mx-1 mb-1"><Attachment media={m.media} /></div>}
              <p className="m-0 break-words whitespace-pre-wrap">{m.text}</p>
              <div className="mt-1 flex justify-end text-[var(--wa-muted)]"><Stamp at={m.sent_at} state={m.state} /></div>
            </article> : <div className={`group flex max-w-[85%] flex-col gap-1 sm:max-w-[65%] ${m.direction === "OUT" ? "items-end self-end" : "items-start self-start"} ${first ? "mt-2" : ""} ${m.reaction?.emoji ? "mb-3.5" : ""}`}>
            <div className={`flex max-w-full items-center gap-2 ${m.direction === "OUT" ? "flex-row-reverse" : ""}`}>
              <Bubble m={m} first={first} />
              {m.wamid && <span className="flex flex-none gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
                <button type="button" aria-label="Quote message" title="Reply" onClick={() => setQuote(m)} className="flex size-7 cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--wa-bubble)] text-[var(--wa-muted)] shadow-sm hover:text-[var(--wa-ink)]"><Reply size={14} /></button>
                {thread.conversation.reactions_enabled && <button type="button" aria-label="React with thumbs up" onClick={() => { void submit(m, "👍"); }} className="flex size-7 cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--wa-bubble)] text-[13px] shadow-sm">👍</button>}
              </span>}
            </div>
            {m.state === "FAILED" && <div className="text-xs text-destructive"><p className="m-0">{typeof m.event?.error === "string" ? m.event.error : "Send failed. Check permissions, suppression and template approval."}</p>{m.resent ? <p className="m-0 mt-1">Sent again</p> : m.resendable && (<button type="button" className="mt-1 cursor-pointer border-0 bg-transparent p-0 text-xs text-destructive underline" disabled={sending} onClick={() => { void submit(m); }}>Send again</button>)}</div>}
            {m.state === "UNKNOWN" && <div className="text-xs text-amber-700"><p className="m-0">Meta may have received this message. It will not be sent again automatically.</p>{m.resent ? <p className="m-0 mt-1">Sent again</p> : m.content.type === "text" && m.resendable && (<button type="button" className="mt-1 cursor-pointer border-0 bg-transparent p-0 text-xs text-amber-700 underline" disabled={sending} onClick={async () => { if (await confirmAction("Send this message again?", "Meta may already have this message. Sending again can create a duplicate.", "Send again")) void submit(m); }}>Send again with duplicate risk</button>)}</div>}
          </div>}
          </Fragment>)}
          {thread && thread.messages.length === 0 && thread.broadcasts.length === 0 && <p className="py-10 text-center text-sm text-[var(--wa-muted)]">No messages yet. Start with an approved template.</p>}
        </div>
        {thread && !atBottom && <button type="button" onClick={() => scroll.current?.scrollTo({ top: scroll.current.scrollHeight, behavior: "smooth" })} className="relative z-10 -mt-12 mb-3 flex cursor-pointer items-center gap-1.5 self-center rounded-full border-0 bg-[var(--wa-bubble)] px-3.5 py-2 text-xs font-semibold text-[var(--wa-ink)] shadow-[0_2px_8px_rgba(11,20,26,0.25)]"><ArrowDown size={14} />Jump to latest{c && c.unread_count > 0 ? ` · ${c.unread_count} new` : ""}</button>}
        {thread && <div className="flex flex-col gap-2.5 bg-[var(--wa-bar)] px-3 py-2.5">
          {!thread.conversation.replies_enabled && <p className="m-0 text-sm text-[var(--op-muted)]">Receiving is enabled. Replies await deployment rollout.</p>}
          {!thread.conversation.phone && <p className="m-0 text-sm text-[var(--op-muted)]">This sender has no verified phone number. Replying is unavailable.</p>}
          {sendError && <p role="alert" className="m-0 text-sm text-destructive">{sendError}</p>}
          {quote && <div className="flex items-center justify-between rounded-xl bg-[var(--op-chip)] px-3 py-2 text-xs"><span className="truncate">Replying to: {quote.content.text}</span><button type="button" className="cursor-pointer border-0 bg-transparent" onClick={() => setQuote(null)} aria-label="Remove quote"><X size={14} /></button></div>}
          {asset && <p className="m-0 flex items-center justify-between rounded-xl bg-[var(--op-chip)] px-3 py-2 text-xs">Attachment: {asset.filename}<button type="button" className="cursor-pointer border-0 bg-transparent" onClick={() => setAsset(null)} aria-label="Remove attachment"><X size={14} /></button></p>}
          {(pickTemplate || templateId || !thread.conversation.can_reply) && <TemplatePicker
            templates={templates} template={template} values={values} disabled={sending}
            required={!thread.conversation.can_reply}
            onPick={(id) => { setTemplateId(id); setValues(NO_VALUES); }}
            onChange={(section, key, value) => setValues((v) => ({ ...v, [section]: { ...v[section], [key]: value } }))}
            onClose={() => { setTemplateId(""); setValues(NO_VALUES); setPickTemplate(false); }}
          />}
          <div className="flex items-end gap-1">
            {thread.conversation.media_enabled && <label className={`flex size-10 flex-none items-center justify-center rounded-full ${attachOff ? "cursor-default opacity-40" : "cursor-pointer hover:bg-[var(--wa-code)]"} ${uploading ? "animate-pulse" : ""}`} title={uploading ? "Uploading…" : templateId ? "Attachments can't be sent with a template" : !thread.conversation.can_reply ? "Attachments need an open reply window" : "Attach file"}><input type="file" className="sr-only" disabled={attachOff || uploading || sending} onChange={(e) => { const file = e.target.files?.[0]; if (file) void attach(file); e.target.value = ""; }} /><span className="sr-only">Attach file</span><Paperclip size={21} className="text-[var(--wa-muted)]" /></label>}
            <button type="button" aria-label="Use a template" aria-pressed={pickTemplate || !!templateId} onClick={() => { if (pickTemplate || templateId) { setTemplateId(""); setValues(NO_VALUES); setPickTemplate(false); } else setPickTemplate(true); }} className={`flex size-10 flex-none cursor-pointer items-center justify-center rounded-full border-0 ${pickTemplate || templateId ? "bg-[var(--wa-code)]" : "bg-transparent hover:bg-[var(--wa-code)]"}`}><svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke={pickTemplate || templateId ? "var(--wa-send)" : "var(--wa-muted)"} strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4" /></svg></button>
            {templateId ? <span className="flex min-h-10 flex-1 items-center rounded-[20px] bg-[var(--wa-input)] px-4 text-[14.5px] text-[var(--wa-muted)]">{templateReady ? "Template ready to send" : "Fill in the template values above"}</span> : !thread.conversation.can_reply ? <span className="flex min-h-10 flex-1 items-center rounded-[20px] bg-[var(--wa-input)] px-4 text-[14.5px] text-[var(--wa-muted)]">Choose a template above to message them</span> : <textarea aria-label="Reply text" placeholder="Type a message" rows={1} maxLength={4096} value={draft} disabled={sending} onChange={(e) => { setDraft(e.target.value); if (selected) drafts.current.set(selected, e.target.value); }} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && canSend) { e.preventDefault(); void submit(); } }} className="max-h-32 min-h-10 min-w-0 flex-1 resize-none border-0 rounded-[20px] bg-[var(--wa-input)] px-4 text-[14.5px] text-[var(--wa-ink)] py-[9px] leading-[22px] outline-none placeholder:text-[var(--wa-muted)] [field-sizing:content]" />}
            <button type="button" aria-label={sending ? "Sending" : "Send"} disabled={!canSend} onClick={() => { void submit(); }} className="ml-1 flex size-10 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--wa-send)] disabled:cursor-default disabled:opacity-40">{sending ? <LoaderCircle size={18} className="animate-spin text-white" /> : <Send size={18} className="text-white" />}</button>
          </div>
        </div>}
      </>}
    </section>

    {c && <aside aria-label="Contact details" className={`${panel} hidden w-[270px] flex-none gap-[18px] overflow-y-auto px-[18px] py-[22px] xl:flex`}>
      <div className="flex flex-col items-center gap-1 text-center">
        <span className="mb-2"><Avatar name={name} size={92} /></span>
        <div className="op-display text-[21px] font-semibold tracking-[-0.03em]">{name}</div>
        {c.phone && <div className="text-[13px] text-[var(--op-muted)]">+{c.phone}</div>}
      </div>
      <div className="flex flex-col text-[13px]">
        <div className="flex items-center gap-2.5 border-b border-[var(--op-line-2)] px-0.5 py-2.5"><span className="flex-1 text-[var(--op-muted)]">Reply window</span><span className={`font-semibold ${c.can_reply ? "text-[var(--op-ok)]" : "text-[var(--op-warn)]"}`}>{c.can_reply ? "Open" : "Template only"}</span></div>
        <div className="flex items-center gap-2.5 border-b border-[var(--op-line-2)] px-0.5 py-2.5"><span className="flex-1 text-[var(--op-muted)]">Last message in</span><span className="font-medium">{c.last_inbound_at ? when(c.last_inbound_at) : "—"}</span></div>
        <div className="flex items-center gap-2.5 px-0.5 py-2.5"><span className="flex-1 text-[var(--op-muted)]">Contact</span>{c.contact_id ? <Link to="/dashboard/contacts" search={{ q: c.phone ?? undefined }} className="font-semibold">In contacts</Link> : <span className="font-medium">Not saved</span>}</div>
      </div>
      <div className="op-soon flex flex-col items-center gap-2 rounded-2xl p-4 text-center text-[13px] text-[var(--op-muted)]"><Soon />Lifetime value, orders, tags and notes</div>
    </aside>}
  </div>;
}

// "9:18" today, "Yesterday", weekday this week, else a short date.
function when(iso: string | null | undefined) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const days = Math.floor((new Date(now.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86_400_000);
  if (days === 0) return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (days === 1) return "Yesterday";
  if (days < 7) return d.toLocaleDateString([], { weekday: "short" });
  return d.toLocaleDateString([], { day: "numeric", month: "short" });
}

// Day dividers carry the date, so each message only shows its time.
function Stamp({ at, state }: { at: string; state?: string | null }) {
  return <span className="inline-flex items-center gap-1 text-[11px] leading-none whitespace-nowrap">
    <time dateTime={at} title={new Date(at).toLocaleString()}>{new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</time>
    {state !== undefined && <Delivery state={state} />}
  </span>;
}

const bubble = (out: boolean, first: boolean) => `relative min-w-[72px] rounded-lg text-[14.2px] leading-[19px] text-[var(--wa-ink)] shadow-[0_1px_0.5px_rgba(11,20,26,0.13)] ${out ? "op-bubble-out bg-[var(--wa-out)]" : "bg-[var(--wa-bubble)]"} ${!first ? "" : out ? "op-tail-out rounded-tr-none" : "op-tail-in rounded-tl-none"}`;

// The time sits inside the bubble: tucked after the last line of text, or over a picture, or under a card.
function Bubble({ m, first }: { m: Message; first: boolean }) {
  const out = m.direction === "OUT";
  const ready = m.media?.state === "READY" ? m.media.kind : null;
  const location = m.content.type === "location" && m.content.raw?.location;
  const contacts = m.content.type === "contacts" && Array.isArray(m.content.raw?.contacts);
  const unsupported = m.content.type === "unsupported";
  const text = location || contacts || unsupported ? "" : bubbleText(m);
  const flush = !!location || (!!ready && ready !== "sticker");
  const overPicture = !text && (ready === "image" || ready === "sticker");
  const stamp = <Stamp at={m.provider_at ?? m.created_at} state={out ? m.state : undefined} />;
  const { header, footer, buttons = [] } = m.content.parts ?? {};
  // Buttons sit under the time, so it can't float over the last line.
  const inline = !!text && !buttons.length;
  return <article className={ready === "sticker" && !text ? "relative" : `${bubble(out, first)} ${flush ? "p-1" : "px-2 py-1.5"}`}>
    {m.quote && <blockquote className="m-0 mb-1 rounded-md border-l-4 border-[var(--wa-action)] bg-[var(--wa-code)] px-2 py-1 text-[13px] leading-[18px]">{m.quote.text}</blockquote>}
    {m.content.reply_to && !m.quote && <p className="m-0 mb-1 text-xs text-[var(--wa-muted)]">Quoted reply</p>}
    {location ? <LocationCard location={m.content.raw!.location as Place} />
      : contacts ? <ContactCards contacts={m.content.raw!.contacts as SharedContact[]} />
      : unsupported ? <UnsupportedNote raw={m.content.raw} /> : null}
    {m.media && <Attachment media={m.media} />}
    {header && <p className="m-0 mb-1 font-semibold break-words">{header}</p>}
    {text && <p className={`m-0 break-words whitespace-pre-wrap ${flush ? "px-1 pt-1 pb-0.5" : ""}`}>{text}{inline && !footer && <span aria-hidden="true" className={`inline-block h-3 ${out ? "w-[74px]" : "w-[54px]"}`} />}</p>}
    {footer && <p className="m-0 mt-1 text-[12.5px] break-words text-[var(--wa-muted)]">{footer}{inline && <span aria-hidden="true" className={`inline-block h-3 ${out ? "w-[74px]" : "w-[54px]"}`} />}</p>}
    {inline ? <span className={`absolute text-[var(--wa-muted)] ${flush ? "right-2 bottom-1.5" : "right-2 bottom-1"}`}>{stamp}</span>
      : overPicture ? <span className="absolute right-2 bottom-2 rounded bg-black/50 px-1.5 py-1 text-white">{stamp}</span>
      : <div className="mt-1 flex justify-end px-1 text-[var(--wa-muted)]">{stamp}</div>}
    {buttons.length > 0 && <div className="-mx-2 -mb-1.5 mt-1 flex flex-col">{buttons.map((b, i) => <span key={i} className="border-t border-[var(--wa-line)] px-2 py-2 text-center text-[13.5px] font-medium text-[var(--wa-action)]">{b}</span>)}</div>}
    {m.reaction?.emoji && <span className={`absolute -bottom-3.5 ${out ? "right-2" : "left-2"} rounded-full border border-[var(--wa-chat)] bg-[var(--wa-bubble)] px-1.5 py-px text-[13px] leading-5 shadow-sm`}>{m.reaction.emoji}</span>}
  </article>;
}

function dayLabel(day: string) {
  const days = Math.round((new Date(new Date().toDateString()).getTime() - new Date(day).getTime()) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return new Date(day).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", year: days > 300 ? "numeric" : undefined });
}

type Item = Message | BroadcastMessage;
const itemAt = (m: Item) => new Date("broadcast_id" in m ? m.sent_at : m.provider_at ?? m.created_at);
const itemSide = (m: Item) => ("broadcast_id" in m ? "CAMPAIGN" : m.direction);

// Marks where a new day starts (for the divider) and the last message of a run from the same
// side within 5 minutes (only that one shows its time; the rest tuck in closer).
function withRuns(items: Item[]) {
  return items.map((item, i) => {
    const day = itemAt(item).toDateString();
    const prev = items[i - 1];
    const newDay = !prev || itemAt(prev).toDateString() !== day ? day : null;
    const first = !prev || newDay !== null || itemSide(prev) !== itemSide(item) || itemAt(item).getTime() - itemAt(prev).getTime() > 5 * 60_000;
    return { item, newDay, first };
  });
}

// WhatsApp lets you reply freely for 24h after the customer's last message.
function Session({ c }: { c: Conversation }) {
  const [now] = useState(Date.now); // ponytail: frozen per conversation open; the hour count is a hint, can_reply is the real gate.
  if (!c.can_reply || !c.last_inbound_at) return <span className="rounded-md bg-[var(--op-warn-bg)] px-[7px] py-px font-semibold text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">Template required</span>;
  const left = Math.max(1, Math.ceil(24 - (now - new Date(c.last_inbound_at).getTime()) / 3_600_000));
  return <span className="rounded-md bg-[var(--op-ok-bg)] px-[7px] py-px font-semibold text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">Session · {left}h left</span>;
}

function missingValues(t: Template, v: Values) {
  return [
    ...t.variables.header.tokens.filter((k) => !v.header[k]?.trim()),
    ...t.variables.body.tokens.filter((k) => !v.body[k]?.trim()),
    ...t.variables.buttons.filter((b) => !v.buttons[String(b.index)]?.trim()).map((b) => b.label),
  ];
}

const CATEGORY_CHIP: Record<string, string> = {
  MARKETING: "bg-[var(--op-peach)] text-[var(--op-rust)]",
  UTILITY: "bg-[var(--op-ok-bg)] text-[var(--op-ok)]",
};
const pretty = (name: string) => name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

function CategoryChip({ category }: { category: string }) {
  return <span className={`flex-none rounded-full px-2 py-px text-[11px] font-semibold ${CATEGORY_CHIP[category] ?? "bg-[var(--op-chip)] text-[var(--op-muted)]"}`}>{category.charAt(0) + category.slice(1).toLowerCase()}</span>;
}

function TemplatePicker({ templates, template, values, disabled, required, onPick, onChange, onClose }: {
  templates: Template[]; template?: Template; values: Values; disabled: boolean; required: boolean;
  onPick: (id: string) => void; onChange: (section: keyof Values, key: string, value: string) => void; onClose: () => void;
}) {
  const [open, setOpen] = useState(!template && !required); // opened by hand from the composer: show the list straight away
  const [query, setQuery] = useState("");
  const field = "min-h-9 w-full rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-[13px] text-[var(--op-ink)] outline-none placeholder:text-[var(--op-muted-2)] focus:border-[#E8A57E] focus:shadow-[0_0_0_4px_rgba(226,86,15,0.12)]";
  const inputs: { section: keyof Values; key: string; label: string; hint: string }[] = template ? [
    ...template.variables.header.tokens.map((k) => ({ section: "header" as const, key: k, label: /^\d+$/.test(k) ? `Header value ${k}` : pretty(k), hint: `{{${k}}} in the header` })),
    ...template.variables.body.tokens.map((k) => ({ section: "body" as const, key: k, label: /^\d+$/.test(k) ? `Value ${k}` : pretty(k), hint: `{{${k}}} in the message` })),
    ...template.variables.buttons.map((b) => ({ section: "buttons" as const, key: String(b.index), label: b.label || `Button ${b.index + 1}`, hint: "Button value" })),
  ] : [];
  const q = query.trim().toLowerCase();
  const shown = q ? templates.filter((t) => t.name.toLowerCase().includes(q) || pretty(t.name).toLowerCase().includes(q) || t.category.toLowerCase().includes(q)) : templates;

  return <div className="flex flex-col gap-3 rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-panel)] p-3">
    <div className="flex items-center gap-2">
      <Popover.Root open={open && !disabled} onOpenChange={(next) => { setOpen(next); setQuery(""); }}>
        <Popover.Trigger disabled={disabled} aria-label="Approved template" className="flex min-h-12 min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 py-2 text-left hover:border-[#E8A57E] disabled:cursor-default">
          <span className="flex size-8 flex-none items-center justify-center rounded-lg bg-[var(--op-peach)] text-[var(--op-rust)]"><FileText size={16} /></span>
          {template ? <span className="flex min-w-0 flex-1 flex-col">
            <span className="truncate text-[13.5px] font-semibold text-[var(--op-ink)]">{pretty(template.name)}</span>
            <span className="flex items-center gap-1.5 text-[11.5px] text-[var(--op-muted)]"><CategoryChip category={template.category} />{template.language}</span>
          </span> : <span className="flex-1 text-[13.5px] text-[var(--op-muted)]">{templates.length ? "Choose an approved template" : "No approved templates yet"}</span>}
          <ChevronDown size={16} className="flex-none text-[var(--op-muted)]" />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content align="start" side="top" sideOffset={8} collisionPadding={12}
            className="op-app z-50 flex max-h-[min(420px,var(--radix-popover-content-available-height))] w-(--radix-popover-trigger-width) min-w-80 flex-col overflow-hidden rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_18px_40px_rgba(0,0,0,0.28)]">
            <div className="flex items-center gap-2 border-b border-[var(--op-line-2)] px-3">
              <Search size={15} className="flex-none text-[var(--op-muted)]" />
              <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search templates" aria-label="Search templates" className="h-11 w-full bg-transparent text-[13px] outline-none placeholder:text-[var(--op-muted)]" />
            </div>
            <ul role="listbox" aria-label="Approved templates" className="m-0 flex list-none flex-col gap-0.5 overflow-y-auto p-1.5">
              {shown.map((t) => {
                const blocked = !t.sendable || t.variables.header.media || t.variables.header.location;
                const on = t.id === template?.id;
                return <li key={t.id} role="option" aria-selected={on} aria-disabled={blocked}>
                  <button type="button" disabled={blocked} onClick={() => { onPick(String(t.id)); setOpen(false); }}
                    className={`flex w-full cursor-pointer flex-col gap-1 rounded-xl border-0 px-3 py-2.5 text-left disabled:cursor-not-allowed disabled:opacity-50 ${on ? "bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-transparent hover:bg-[var(--op-chip)]"}`}>
                    <span className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 truncate text-[13px] font-semibold">{pretty(t.name)}</span>
                      <CategoryChip category={t.category} />
                      <span className="flex-none text-[11px] text-[var(--op-muted)]">{t.language}</span>
                      {on && <Check size={14} className="flex-none text-[var(--op-rust)]" />}
                    </span>
                    <span className="line-clamp-1 text-[12px] text-[var(--op-muted)]">{blocked ? (t.sendable ? "Has a media or location header: send it from Campaigns" : t.reason ?? "Not sendable yet") : t.components?.body?.text ?? "No body text"}</span>
                  </button>
                </li>;
              })}
              {!shown.length && <li className="px-3 py-6 text-center text-[13px] text-[var(--op-muted)]">{templates.length ? "No templates match" : "Create and get a template approved first"}</li>}
            </ul>
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
      {!required && <button type="button" onClick={onClose} aria-label="Back to a plain reply" className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-[var(--op-muted)] hover:bg-[var(--op-chip)]"><X size={16} /></button>}
    </div>
    {required && !template && <p className="m-0 flex items-center gap-2 rounded-xl bg-[var(--op-warn-bg)] px-3 py-2 text-xs text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]"><Clock size={14} className="flex-none" />Their last message was over 24 hours ago, so WhatsApp only allows an approved template.</p>}
    {template && <div className={`grid gap-3 ${inputs.length ? "md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]" : ""}`}>
      <div className="max-h-64 overflow-y-auto rounded-2xl">
        <TemplatePreview components={template.components} values={{ header: values.header, body: values.body }} />
      </div>
      {inputs.length > 0 && <div className="flex flex-col gap-2.5">
        <p className="m-0 text-[12px] font-semibold text-[var(--op-ink-3)]">Fill in the values</p>
        {inputs.map((x) => <label key={`${x.section}-${x.key}`} className="flex flex-col gap-1 text-[12px] font-medium text-[var(--op-ink-2)]">
          {x.label}
          <input value={values[x.section][x.key] ?? ""} placeholder={x.hint} disabled={disabled} onChange={(e) => onChange(x.section, x.key, e.target.value)} className={field} />
        </label>)}
      </div>}
    </div>}
  </div>;
}

// Search saved contacts as you type, then open (or reuse) a conversation with one.
function StartConversation({ onOpen }: { onOpen: (contactId: string) => Promise<void> }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<{ id: string; name: string; phone: { country_code: string; number: string } }[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => {
      api<{ contacts: NonNullable<typeof found> }>(`/contacts?limit=6${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ""}`).then((d) => setFound(d.contacts)).catch((e: Error) => setError(e.message));
    }, 250);
    return () => clearTimeout(timer);
  }, [q]);
  return <div className="flex flex-col gap-1.5 rounded-2xl bg-[var(--op-peach-3)] p-2 shadow-[inset_0_0_0_1px_var(--op-peach-line-2)]">
    <input autoFocus aria-label="Find a contact" placeholder="Find a contact by name or number" value={q} onChange={(e) => setQ(e.target.value)} className="min-h-9 rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-[13px] outline-none focus:border-[#E8A57E]" />
    {error && <p role="alert" className="m-0 px-1 text-xs text-destructive">{error}</p>}
    {found?.map((x) => <button type="button" key={x.id} onClick={() => { setError(""); onOpen(x.id).catch((e: Error) => setError(e.message)); }} className="flex cursor-pointer items-center gap-2.5 rounded-xl border-0 bg-transparent px-1.5 py-1.5 text-left hover:bg-[var(--op-card)]">
      <Avatar name={x.name} size={30} />
      <span className="flex min-w-0 flex-col"><span className="truncate text-[13px] font-semibold">{x.name}</span><span className="text-[11px] text-[var(--op-muted)]">+{[x.phone?.country_code, x.phone?.number].filter(Boolean).join(" ")}</span></span>
    </button>)}
    {found && !found.length && <p className="m-0 px-1 py-1 text-xs text-[var(--op-muted)]">No contacts match. Add them on the <Link to="/dashboard/contacts" className="font-semibold text-[#C2410C]">Contacts</Link> page.</p>}
  </div>;
}
