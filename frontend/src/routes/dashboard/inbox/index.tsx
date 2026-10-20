import { createFileRoute, Link } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { Check, CheckCheck, LoaderCircle, MessageCircle, Paperclip, Reply, Search, Send, X } from "lucide-react";
import { API } from "@/lib/api";
import { connectInboxLive, type InboxLiveState } from "@/lib/inbox-live";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";

export const Route = createFileRoute("/dashboard/inbox/")({ component: Inbox });

type Conversation = {
  id: string; contact_id: number | null; phone: string | null; profile_name: string;
  preview?: string | null; content_unavailable?: boolean; unread_count: number; revision: number; read_seq: number; can_reply: boolean;
  replies_enabled: boolean; media_enabled: boolean; reactions_enabled: boolean;
};
type Message = {
  id: string; seq: number; direction: "IN" | "OUT"; created_at: string; provider_at: string | null;
  wamid: string | null; state: string | null;
  content: { type: string; text: string; reply_to?: string; raw?: Record<string, unknown> };
  event?: { error?: unknown; response?: { error?: unknown } };
  media?: { id: string; kind: string; state: string; filename: string };
  quote?: { text: string };
  reaction?: { emoji: string };
};
type Thread = { conversation: Conversation; messages: Message[]; revision: number; through_seq: number; before_seq: number | null };
type Template = { id: number; name: string; language: string };
type Pending = { key: string; body: Record<string, unknown> };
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
function Delivery({ state }: { state: string | null }) {
  if (state === "READ" || state === "DELIVERED") return <span className={state === "READ" ? "flex items-center gap-1 text-blue-600" : "flex items-center gap-1"}><CheckCheck size={14} />{state.toLowerCase()}</span>;
  if (state === "SENT") return <span className="flex items-center gap-1"><Check size={14} />sent</span>;
  return <span className={state === "UNKNOWN" || state === "FAILED" ? "text-amber-700 dark:text-amber-400" : ""}>{state?.toLowerCase().replaceAll("_", " ")}</span>;
}
function Attachment({ media }: { media: NonNullable<Message["media"]> }) {
  const [error, setError] = useState("");
  const url = `${API}/inbox/media/${media.id}`;
  if (media.state !== "READY") return <div className="text-xs text-muted-foreground"><p>Attachment: {media.state.toLowerCase()}</p>{media.state === "FAILED" && <button className="underline" onClick={() => { void api(`/inbox/media/${media.id}/retry`, { method: "POST" }).catch((e: Error) => setError(e.message)); }}>Retry download</button>}{error && <p role="alert">{error}</p>}</div>;
  return <div className="mt-2">
    {(media.kind === "image" || media.kind === "sticker") && <img src={url} alt={media.filename} className="max-h-64 max-w-full rounded" loading="lazy" />}
    {media.kind === "audio" && <audio controls src={url} className="max-w-full" />}
    {media.kind === "video" && <video controls src={url} className="max-h-64 max-w-full rounded" preload="metadata" />}
    <a href={url} target="_blank" rel="noreferrer" className="text-xs underline">Download {media.filename}</a>
  </div>;
}

function Inbox() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [listCursor, setListCursor] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [onlyUnread, setOnlyUnread] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [listError, setListError] = useState("");
  const [threadError, setThreadError] = useState("");
  const [sendError, setSendError] = useState("");
  const [draft, setDraft] = useState("");
  const drafts = useRef(new Map<string, string>());
  const pending = useRef(new Map<string, Pending>());
  const [retryPending, setRetryPending] = useState(false);
  const [sending, setSending] = useState(false);
  const [quote, setQuote] = useState<Message | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [variables, setVariables] = useState("{}");
  const [asset, setAsset] = useState<{ id: string; kind: string; filename: string } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [newContact, setNewContact] = useState("");
  const [contacts, setContacts] = useState<{ id: number; name: string }[]>([]);
  const threadRef = useRef<Thread | null>(null);
  const selectedRef = useRef(selected);
  const [liveState, setLiveState] = useState<InboxLiveState>("connecting");
  const liveRef = useRef(false);
  useEffect(() => { selectedRef.current = selected; threadRef.current = thread; }, [selected, thread]);
  const scroll = useRef<HTMLDivElement>(null);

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
        const current = threadRef.current;
        if (!current || current.conversation.id !== cid) {
          const data = await api<Thread>(`/inbox/conversations/${cid}/messages`);
          if (stopped || selectedRef.current !== cid) return;
          threadRef.current = data; setThread(data);
          requestAnimationFrame(() => scroll.current?.scrollTo({ top: scroll.current.scrollHeight }));
        } else {
          let page = current;
          // Drain the durable cursor, including changes missed while disconnected.
          for (let pages = 0; pages < 10; pages++) {
            const data = await api<{ reset: boolean; has_more?: boolean; revision: number; messages: Message[]; conversation: Conversation }>(`/inbox/conversations/${cid}/changes?after_revision=${page.revision}`);
            if (stopped || selectedRef.current !== cid) return;
            if (data.reset) { threadRef.current = null; dirty = true; break; }
            const nearBottom = !scroll.current || scroll.current.scrollHeight - scroll.current.scrollTop - scroll.current.clientHeight < 120;
            const messages = merge(page.messages, data.messages);
            const updated = { ...page, conversation: data.conversation, revision: data.revision, messages,
              through_seq: messages.at(-1)?.seq ?? page.through_seq };
            threadRef.current = updated; setThread(updated);
            page = updated;
            if (nearBottom) requestAnimationFrame(() => scroll.current?.scrollTo({ top: scroll.current.scrollHeight }));
            if (!data.has_more) break;
            if (pages === 9) dirty = true;
          }
        }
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
    void api<{ templates: Template[] }>("/templates?status=APPROVED&limit=200").then((d) => setTemplates(d.templates)).catch(() => {});
    void api<{ contacts: { id: number; name: string }[] }>("/contacts?limit=100").then((d) => setContacts(d.contacts)).catch(() => {});
  }, []);

  function selectConversation(cid: string | null) {
    selectedRef.current = cid;
    threadRef.current = null;
    setThread(null); setThreadError(""); setSendError(""); setQuote(null); setAsset(null); setTemplateId("");
    setDraft(cid ? drafts.current.get(cid) ?? "" : ""); setRetryPending(cid ? pending.current.has(cid) : false);
    setSelected(cid);
  }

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
      let attempt = pending.current.get(cid);
      if (!attempt) {
        const body: Record<string, unknown> = reaction !== undefined
          ? { type: "reaction", reply_to: resend?.id, emoji: reaction }
          : templateId ? { type: "template", template_id: Number(templateId), variables: JSON.parse(variables), reply_to: quote?.id }
          : asset ? { type: asset.kind, asset_id: asset.id, text: draft, reply_to: quote?.id }
          : { type: "text", text: resend?.content.text ?? draft, reply_to: quote?.id };
        if (resend && reaction === undefined) { body.resend_of = resend.id; body.confirm_duplicate_risk = true; }
        attempt = { key: crypto.randomUUID(), body }; pending.current.set(cid, attempt);
      }
      await api(`/inbox/conversations/${cid}/messages`, { ...json(attempt.body), headers: { "Content-Type": "application/json", "Idempotency-Key": attempt.key } });
      pending.current.delete(cid); drafts.current.delete(cid);
      if (selectedRef.current === cid) { setDraft(""); setQuote(null); setAsset(null); setRetryPending(false); }
      window.dispatchEvent(new Event(INBOX_CHANGED));
    } catch (e) {
      if (selectedRef.current === cid) { setSendError((e as Error).message); setRetryPending(pending.current.has(cid)); }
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

  return <div className="flex h-[calc(100dvh-4rem)] min-h-0 flex-col p-3 md:p-5">
    <div className="mb-4 flex items-center gap-2"><MessageCircle className="size-5" /><h1 className="text-xl font-semibold">Inbox</h1><span className="text-sm text-muted-foreground">Shared with your team</span><span role="status" className="text-xs text-muted-foreground">{liveState === "live" ? "Live" : liveState === "offline" ? "Offline" : liveState === "connecting" ? "Connecting…" : "Reconnecting…"}</span><Link to="/dashboard/inbox/events" className="ml-auto text-xs text-muted-foreground underline">Webhook recovery</Link></div>
    <div className="grid min-h-0 flex-1 overflow-hidden rounded-xl border md:grid-cols-[300px_1fr]">
      <aside className={`${selected ? "hidden md:flex" : "flex"} min-h-0 flex-col border-r bg-muted/20`}>
        <div className="space-y-3 border-b p-3">
          <label className="relative block"><Search className="absolute left-2 top-2.5 size-4 text-muted-foreground" /><Input aria-label="Search conversations" placeholder="Search name or number" value={query} onChange={(e) => setQuery(e.target.value)} className="pl-8" /></label>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyUnread} onChange={(e) => setOnlyUnread(e.target.checked)} />Unread only</label>
          <div className="flex gap-2"><select aria-label="Start conversation with contact" value={newContact} onChange={(e) => setNewContact(e.target.value)} className="min-w-0 flex-1 rounded border bg-background p-1 text-sm"><option value="">Start a conversation…</option>{contacts.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select><Button size="sm" disabled={!newContact} onClick={() => { void api<Conversation>("/inbox/conversations", json({ contact_id: Number(newContact) })).then((c) => { selectConversation(c.id); void loadList(); }).catch((e: Error) => setListError(e.message)); }}>Open</Button></div>
        </div>
        {listError && <p role="alert" className="p-3 text-sm text-destructive">{listError}</p>}
        <div className="min-h-0 flex-1 overflow-y-auto">
          {conversations.map((c) => <button key={c.id} onClick={() => selectConversation(c.id)} className={`flex w-full items-center gap-3 border-b p-4 text-left hover:bg-muted ${selected === c.id ? "bg-muted" : ""}`}>
            <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">{(c.profile_name || c.phone || "?").slice(0, 1)}</span>
            <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium">{c.profile_name || c.phone || "Phone-less customer"}</span><span className="text-xs text-muted-foreground">{c.content_unavailable ? "History temporarily unavailable" : c.preview || (c.phone ? `+${c.phone}` : "Reply unavailable for this identity")}</span></span>
            {c.unread_count > 0 && <Badge>{c.unread_count}</Badge>}
          </button>)}
          {!conversations.length && !listError && <p className="p-6 text-sm text-muted-foreground">No conversations yet. Incoming messages will appear here.</p>}
          {listCursor && <Button variant="ghost" className="w-full" onClick={() => { void loadList(listCursor).catch((e: Error) => setListError(e.message)); }}>Load more</Button>}
        </div>
      </aside>
      <main className={`${selected ? "flex" : "hidden md:flex"} min-h-0 min-w-0 flex-col`}>
        {!selected ? <div className="m-auto p-6 text-center text-muted-foreground"><MessageCircle className="mx-auto mb-3 size-10" />Choose a conversation to view messages.</div> : <>
          <header className="flex items-center gap-3 border-b px-4 py-3"><Button variant="ghost" size="sm" className="md:hidden" onClick={() => selectConversation(null)}>Back</Button><div><p className="font-medium">{thread?.conversation.profile_name || thread?.conversation.phone || "Conversation"}</p><p className="text-xs text-muted-foreground">{thread?.conversation.can_reply ? "24-hour reply window open" : "Approved template required"}</p></div></header>
          {threadError && <p role="alert" className="border-b p-3 text-sm text-destructive">{threadError}</p>}
          <div ref={scroll} onScroll={() => { void markRead(); }} className="min-h-0 flex-1 space-y-3 overflow-y-auto bg-muted/15 p-4" aria-live="polite">
            {!thread && !threadError && <LoaderCircle className="mx-auto animate-spin" aria-label="Loading conversation" />}
            {thread?.before_seq && <Button variant="outline" size="sm" className="mx-auto block" onClick={() => {
              const cid = selected; void api<Thread>(`/inbox/conversations/${cid}/messages?before_seq=${thread.before_seq}`).then((d) => { if (selectedRef.current === cid) setThread((t) => t ? { ...t, messages: merge(d.messages, t.messages), before_seq: d.before_seq } : t); }).catch((e: Error) => setThreadError(e.message));
            }}>Earlier messages</Button>}
            {thread?.messages.map((m) => <article key={m.id} className={`group max-w-[85%] rounded-xl border px-3 py-2 md:max-w-[75%] ${m.direction === "OUT" ? "ml-auto bg-primary/5" : "mr-auto bg-background"}`}>
              {m.quote && <blockquote className="mb-2 border-l-2 border-primary/40 pl-2 text-xs text-muted-foreground">{m.quote.text}</blockquote>}
              {m.content.reply_to && <p className="mb-1 text-xs text-muted-foreground">Quoted reply</p>}
              <p className="whitespace-pre-wrap break-words text-sm">{m.content.text || `[${m.content.type}]`}</p>
              {m.media && <Attachment media={m.media} />}
              {m.reaction?.emoji && <span className="mt-1 inline-block rounded-full border bg-background px-2 py-0.5 text-sm">{m.reaction.emoji}</span>}
              <div className="mt-2 flex items-center justify-end gap-2 text-[11px] text-muted-foreground"><time dateTime={m.provider_at ?? m.created_at}>{new Date(m.provider_at ?? m.created_at).toLocaleString()}</time>{m.direction === "OUT" && <Delivery state={m.state} />}</div>
              {m.state === "FAILED" && <p className="mt-1 text-xs text-destructive">{typeof m.event?.error === "string" ? m.event.error : "Send failed. Check permissions, suppression and template approval."}</p>}
              {m.state === "UNKNOWN" && <div className="mt-2 text-xs text-amber-700 dark:text-amber-400"><p>Meta may have received this message. It will not be sent again automatically.</p>{m.content.type === "text" && <button className="mt-1 underline" onClick={() => { if (window.confirm("Meta may already have this message. Sending again can create a duplicate. Send a separate message?")) void submit(m); }}>Send again with duplicate risk</button>}</div>}
              {m.wamid && <div className="mt-1 flex justify-end gap-3 text-xs"><button aria-label="Quote message" onClick={() => setQuote(m)} className="flex items-center gap-1 text-muted-foreground hover:text-foreground"><Reply size={12} />Reply</button>{thread.conversation.reactions_enabled && <button onClick={() => { void submit(m, "👍"); }}>👍</button>}</div>}
            </article>)}
            {thread && thread.messages.length === 0 && <p className="py-10 text-center text-sm text-muted-foreground">No messages yet. Start with an approved template.</p>}
          </div>
          {thread && <div className="space-y-2 border-t p-3">
            {!thread.conversation.replies_enabled && <p className="text-sm text-muted-foreground">Receiving is enabled. Replies await deployment rollout.</p>}
            {!thread.conversation.phone && <p className="text-sm text-muted-foreground">This sender has no verified phone number. Replying is unavailable.</p>}
            {sendError && <p role="alert" className="text-sm text-destructive">{sendError}</p>}
            {quote && <div className="flex items-center justify-between rounded bg-muted p-2 text-xs"><span className="truncate">Replying to: {quote.content.text}</span><button onClick={() => setQuote(null)} aria-label="Remove quote"><X size={14} /></button></div>}
            {asset && <p className="flex items-center justify-between text-xs">Attachment: {asset.filename}<button onClick={() => setAsset(null)} aria-label="Remove attachment"><X size={14} /></button></p>}
            <select aria-label="Approved template" value={templateId} disabled={sending || retryPending} onChange={(e) => setTemplateId(e.target.value)} className="w-full rounded-md border bg-background p-2 text-sm"><option value="">{thread.conversation.can_reply ? "Free-form reply (or choose a template)" : "Choose an approved template"}</option>{templates.map((t) => <option key={t.id} value={t.id}>{t.name} · {t.language}</option>)}</select>
            {templateId && <details><summary className="cursor-pointer text-xs">Template variable values</summary><textarea aria-label="Template variables as JSON" className="mt-1 w-full rounded border p-2 font-mono text-xs" value={variables} onChange={(e) => setVariables(e.target.value)} placeholder={'{"body":{"1":"value"}}'} disabled={sending || retryPending} /></details>}
            {!templateId && <textarea aria-label="Reply text" placeholder="Write a reply…" rows={2} maxLength={4096} value={draft} disabled={sending || retryPending} onChange={(e) => { setDraft(e.target.value); if (selected) drafts.current.set(selected, e.target.value); }} className="w-full resize-none rounded-md border bg-background p-2 text-sm" />}
            <div className="flex items-center justify-between gap-2">
              {thread.conversation.media_enabled && <label className="cursor-pointer text-sm"><input type="file" className="sr-only" disabled={uploading || sending || retryPending} onChange={(e) => { const file = e.target.files?.[0]; if (file) void attach(file); e.target.value = ""; }} /><span className="flex items-center gap-1"><Paperclip size={16} />{uploading ? "Uploading…" : "Attach"}</span></label>}
              <div className="ml-auto flex gap-2">{retryPending && <Button variant="ghost" size="sm" onClick={() => { if (selected && window.confirm("Discard this local retry? The server may already have queued it. Check the thread before sending a new message.")) { pending.current.delete(selected); setRetryPending(false); } }}>Discard retry</Button>}<Button size="sm" disabled={sending || uploading || !thread.conversation.replies_enabled || !thread.conversation.phone || (!retryPending && (!templateId && (!thread.conversation.can_reply || (!draft.trim() && !asset))))} onClick={() => { void submit(); }}><Send className="size-4" />{sending ? "Submitting…" : retryPending ? "Retry same request" : "Send"}</Button></div>
            </div>
          </div>}
        </>}
      </main>
    </div>
  </div>;
}
