// Settings for session message steps: text, media, location and contact cards, plus what every
// one shares (quoting, and what to do once the 24-hour window has closed). Every setting here is
// one the WhatsApp Cloud API documents for that message type.
import { useEffect, useRef, useState } from "react"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import {
  CAPTION_MAX,
  ICONS,
  MEDIA_NODES,
  MEDIA_SPECS,
  TEXT_MAX,
  VARIABLES,
  api,
  contactProblem,
  formatSize,
  type CatalogEntry,
  type ContactCard,
  type ContactsProps,
  type FlowNode,
  type LocationProps,
  type Media,
  type MediaKind,
  type MediaProps,
  type SessionProps,
  type Template,
  type TextProps,
  type WaitingProps,
  type WindowFallback,
} from "./-flow"
import { Heading, Switch, TemplateFields, label } from "./-inspector"
import { InteractiveFields } from "./-interactive-panel"

type Props = {
  node: FlowNode
  entry: CatalogEntry
  templates: Template[]
  media: Map<number, Media>
  onMedia: (files: Media[]) => void
  problem?: string
  onChange: (properties: Record<string, unknown>) => void
  onDelete: () => void
}

export const field =
  "min-h-10 min-w-0 rounded-xl border-0 bg-[var(--op-field)] px-3 text-[13px] text-[var(--op-ink)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] outline-none"
export const hint = "text-[11px] leading-[1.45] text-[var(--op-muted)]"
export const optional = <span className="font-normal text-[var(--op-muted)]">optional</span>
export const required = <span className="text-[#C2410C]">*</span>

export function MessagePanel({ node, entry, templates, media, onMedia, problem, onChange, onDelete }: Props) {
  const props = node.properties as SessionProps
  const set = (patch: Record<string, unknown>) => onChange({ ...node.properties, ...patch })
  const kind = MEDIA_NODES[node.type]

  return (
    <>
      <Heading kicker={`Send · ${entry.label}`} title={entry.label === "Text" ? "Text message" : entry.label} icon={ICONS[node.type]} session onDelete={onDelete} />
      <div className="flex items-start gap-2 rounded-xl bg-[var(--op-peach-2)] px-2.5 py-2 text-[11px] leading-[1.45] text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line-2)]">
        <svg aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2" strokeLinecap="round" className="mt-px flex-none"><path d="M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM12 7.5V12l3 2" /></svg>
        <span>Session message. WhatsApp only delivers it within 24 hours of the contact’s last message. Choose what happens otherwise under “If the 24-hour window has closed”.</span>
      </div>
      {problem && (
        <div className="rounded-xl bg-[var(--op-warn-bg)] px-3 py-2 text-xs text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">{problem}</div>
      )}

      {node.type === "send_text" && <TextFields props={node.properties as TextProps} set={set} />}
      {kind && <MediaFields kind={kind} props={node.properties as MediaProps} media={media} onMedia={onMedia} set={set} />}
      {node.type === "send_location" && <LocationFields props={node.properties as LocationProps} set={set} />}
      {node.type === "send_contacts" && <ContactsFields props={node.properties as ContactsProps} set={set} />}
      {entry.group === "interactive" && <InteractiveFields node={node} media={media} onMedia={onMedia} set={set} />}

      <div className="flex flex-col rounded-[14px] shadow-[inset_0_0_0_1px_var(--op-line)]">
        <div className="px-3 pt-3 pb-1 text-xs font-semibold text-[var(--op-ink-2)]">Delivery</div>
        {node.type === "send_text" && (
          <ToggleRow
            on={(node.properties as TextProps).preview_url}
            label="Show link preview"
            hint="Previews the first http(s) link in the message, when WhatsApp can fetch one."
            onFlip={(on) => set({ preview_url: on })}
          />
        )}
        {node.type === "send_audio" && (
          <ToggleRow
            on={!!(node.properties as MediaProps).voice}
            label="Send as a voice message"
            hint="Needs an OGG file with the Opus codec. The play button shows for files up to 512 KB."
            onFlip={(on) => set({ voice: on })}
          />
        )}
        <ToggleRow
          on={props.reply_to_trigger}
          label="Reply to their message"
          hint="Quotes the message that started this flow."
          onFlip={(on) => set({ reply_to_trigger: on })}
        />
      </div>

      <WindowFields props={props} templates={templates} id={`fallback-${node.id}`} set={set} waits={!!(node.properties as Partial<WaitingProps>).wait_for_reply} />

      <div className={`${hint} px-0.5`}>Limits follow the WhatsApp Cloud API docs. OpenPing checks files and lengths before a flow goes live.</div>
    </>
  )
}

export function ToggleRow({ on, label: text, hint: help, onFlip }: { on: boolean; label: string; hint: string; onFlip: (on: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={() => onFlip(!on)}
      className="flex min-h-12 cursor-pointer items-center gap-2.5 border-0 border-t border-[var(--op-chip)] bg-transparent px-3 py-1.5 text-left"
    >
      <span className="flex flex-1 flex-col"><span className="text-[13px] font-medium text-[var(--op-ink)]">{text}</span><span className="text-[11px] leading-[1.4] text-[var(--op-muted)]">{help}</span></span>
      <Switch on={on} />
    </button>
  )
}

export function Segmented<T extends string>({ options, value, onPick, name }: { options: [T, string][]; value: T; onPick: (v: T) => void; name: string }) {
  return (
    <div role="radiogroup" aria-label={name} className="grid rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]" style={{ gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` }}>
      {options.map(([id, text]) => {
        const on = value === id
        return (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => onPick(id)}
            className={`min-h-8 cursor-pointer rounded-full border-0 text-xs font-semibold text-[var(--op-ink)] ${on ? "bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent"}`}
          >
            {text}
          </button>
        )
      })}
    </div>
  )
}

export function RadioCard({ on, label: text, hint: help, onPick }: { on: boolean; label: string; hint: string; onPick: () => void }) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={on}
      onClick={onPick}
      className={`flex cursor-pointer items-start gap-2.5 rounded-[14px] border-0 px-3 py-2.5 text-left ${on ? "bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1.5px_#E2560F]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1px_var(--op-line)]"}`}
    >
      <span className="mt-px size-4 flex-none rounded-full bg-white" style={{ border: on ? "5px solid #E2560F" : "1.5px solid #C7C7CC" }} />
      <span className="flex flex-col gap-0.5"><span className="text-[13px] font-semibold text-[var(--op-ink)]">{text}</span><span className="text-[11px] leading-[1.4] text-[var(--op-muted)]">{help}</span></span>
    </button>
  )
}

const WINDOW_OPTIONS: [WindowFallback, string, string][] = [
  ["template", "Send a template instead", "Keeps the conversation going with an approved template."],
  ["skip", "Skip this step", "Moves on to the next step without sending."],
  ["error", "Take the “Not sent” path", "Follows this step’s Not sent connection, or ends the flow if there isn’t one."],
]

function WindowFields({ props, templates, id, set, waits }: {
  props: SessionProps
  templates: Template[]
  id: string
  set: (p: Record<string, unknown>) => void
  waits: boolean
}) {
  return (
    <div className="flex flex-col gap-2">
      <span className={label}>If the 24-hour window has closed</span>
      <div role="radiogroup" aria-label="If the 24-hour window has closed" className="flex flex-col gap-2">
        {WINDOW_OPTIONS.map(([value, text, help]) => (
          <RadioCard key={value} on={props.if_window_closed === value} label={text} hint={help} onPick={() => set({ if_window_closed: value })} />
        ))}
      </div>
      {props.if_window_closed === "template" && (
        <div className="flex flex-col gap-[18px] rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line-4)]">
          <TemplateFields id={id} props={props.fallback_template} templates={templates} onChange={(t) => set({ fallback_template: t })} />
        </div>
      )}
      <div className={hint}>
        A refusal from WhatsApp (for example a file it can’t play) also takes the Not sent path.
        {waits && " This step waits for a reply, so skipping it or sending the template follows “No reply”."}
      </div>
    </div>
  )
}

// ---- Text ----

type Format = { label: string; aria: string; tip: string; wrap?: string; prefix?: string; placeholder: string; style?: React.CSSProperties }
const FORMATS: Format[] = [
  { label: "B", aria: "Bold", tip: "*bold*", wrap: "*", placeholder: "bold", style: { fontWeight: 800 } },
  { label: "I", aria: "Italic", tip: "_italic_", wrap: "_", placeholder: "italic", style: { fontStyle: "italic" } },
  { label: "S", aria: "Strikethrough", tip: "~strike~", wrap: "~", placeholder: "strike", style: { textDecoration: "line-through" } },
  { label: "</>", aria: "Monospace", tip: "```mono```", wrap: "```", placeholder: "mono", style: { fontFamily: "ui-monospace, monospace" } },
  { label: "•", aria: "Bulleted list", tip: "- item", prefix: "- ", placeholder: "item" },
  { label: "1.", aria: "Numbered list", tip: "1. item", prefix: "1. ", placeholder: "item" },
  { label: "❝", aria: "Quote", tip: "> quote", prefix: "> ", placeholder: "quote" },
]

/** Applies a format or inserts text at the textarea's selection; returns the new value and selection. */
function edit(value: string, start: number, end: number, f: Format | { insert: string }): [string, number, number] {
  if ("insert" in f) return [value.slice(0, start) + f.insert + value.slice(end), start + f.insert.length, start + f.insert.length]
  const picked = value.slice(start, end)
  if (f.wrap) {
    const inner = picked || f.placeholder
    const next = value.slice(0, start) + f.wrap + inner + f.wrap + value.slice(end)
    return [next, start + f.wrap.length, start + f.wrap.length + inner.length]
  }
  // Line formats prefix every selected line, or start a new line for an empty selection mid-text.
  const lineStart = value.lastIndexOf("\n", start - 1) + 1
  if (!picked && value.slice(lineStart, start).trim()) {
    const insert = `\n${f.prefix}${f.placeholder}`
    return [value.slice(0, start) + insert + value.slice(end), start + 1 + f.prefix!.length, start + insert.length]
  }
  const block = value.slice(lineStart, end) || f.placeholder
  const lines = block.split("\n").map((l, i) => `${f.prefix === "1. " ? `${i + 1}. ` : f.prefix}${l}`).join("\n")
  return [value.slice(0, lineStart) + lines + value.slice(end), lineStart, lineStart + lines.length]
}

function TextFields({ props, set }: { props: TextProps; set: (p: Record<string, unknown>) => void }) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const apply = (f: Format | { insert: string }) => {
    const el = ref.current
    const [start, end] = el ? [el.selectionStart, el.selectionEnd] : [props.text.length, props.text.length]
    const [next, s0, s1] = edit(props.text, start, end, f)
    if (next.length > TEXT_MAX) return
    set({ text: next })
    requestAnimationFrame(() => {
      el?.focus()
      el?.setSelectionRange(s0, s1)
    })
  }
  const count = props.text.length

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between">
        <label htmlFor="op-text-body" className={label}>Message</label>
        <span className="text-[11px] tabular-nums" style={{ color: count > TEXT_MAX - 196 ? "var(--op-bad)" : "var(--op-muted)" }}>
          {count.toLocaleString("en-US")} / {TEXT_MAX.toLocaleString("en-US")}
        </span>
      </div>
      <div className="overflow-hidden rounded-2xl bg-[var(--op-field)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]">
        <div role="toolbar" aria-label="Formatting" className="flex flex-wrap gap-0.5 px-1.5 pt-1.5">
          {FORMATS.map((f) => (
            <button
              key={f.aria}
              type="button"
              onClick={() => apply(f)}
              aria-label={f.aria}
              title={f.tip}
              className="h-[30px] min-w-8 cursor-pointer rounded-lg border-0 bg-transparent text-[13px] font-semibold text-[var(--op-ink-2)] hover:bg-[var(--op-field-hover)]"
              style={f.style}
            >
              {f.label}
            </button>
          ))}
        </div>
        <textarea
          ref={ref}
          id="op-text-body"
          rows={7}
          value={props.text}
          maxLength={TEXT_MAX}
          onChange={(e) => set({ text: e.target.value })}
          placeholder="Hi {{contact.first_name|there}}, thanks for writing to us!"
          className="block w-full resize-y border-0 bg-transparent px-3 pt-2 pb-3 text-[13px] leading-normal text-[var(--op-ink)] outline-none"
        />
      </div>
      <VariableChips onInsert={(v) => apply({ insert: v })} />
      <div className={hint}>
        WhatsApp formatting: *bold*, _italic_, ~strike~, ```mono```, `code`, lists and &gt; quotes. A variable with no value sends the text after its |, e.g. {"{{contact.first_name|there}}"}.
      </div>
    </div>
  )
}

export function VariableChips({ onInsert }: { onInsert: (text: string) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-[var(--op-muted)]">Insert</span>
      {VARIABLES.map(([v, name]) => (
        <button
          key={v}
          type="button"
          onClick={() => onInsert(`{{${v}}}`)}
          title={`{{${v}}}`}
          className="min-h-8 cursor-pointer rounded-full border-0 bg-[var(--op-peach)] px-2.5 text-[11px] font-semibold text-[var(--op-rust-2)]"
        >
          {name}
        </button>
      ))}
    </div>
  )
}

// ---- Media ----

const fileUrl = (id: number) => `${API}/flows/media/${id}/file`

/** A media step's file, caption and file name. fileOnly: just the file (an interactive header);
 *  linkOnly: only a public link, where Meta documents no uploaded media. */
export function MediaFields({ kind, props, media, onMedia, set, fileOnly, linkOnly, label: title = "File" }: {
  kind: MediaKind
  props: Pick<MediaProps, "source" | "media_id" | "url"> & Partial<MediaProps>
  media: Map<number, Media>
  onMedia: (files: Media[]) => void
  set: (p: Record<string, unknown>) => void
  fileOnly?: boolean
  linkOnly?: boolean
  label?: string
}) {
  const spec = MEDIA_SPECS[kind]
  const [tab, setTab] = useState<"upload" | "library" | "url">(linkOnly || props.source === "url" ? "url" : props.media_id ? "library" : "upload")
  const [library, setLibrary] = useState<Media[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [over, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const file = props.source === "file" && props.media_id ? media.get(props.media_id) : undefined

  useEffect(() => {
    if (linkOnly) return
    let cancelled = false
    api<Media[]>(`/flows/media?kind=${kind}`)
      .then((files) => {
        if (cancelled) return
        setLibrary(files)
        onMedia(files)
      })
      .catch(() => !cancelled && setLibrary([]))
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load once per step kind
  }, [kind, linkOnly])

  const choose = (m: Media) => {
    const patch: Record<string, unknown> = { source: "file", media_id: m.id }
    if (kind === "document" && !fileOnly && !props.filename?.trim()) patch.filename = m.filename
    set(patch)
  }

  const upload = async (f: File) => {
    setBusy(true)
    setError("")
    try {
      const body = new FormData()
      body.append("file", f)
      const res = await fetch(`${API}/flows/media?kind=${kind}`, { method: "POST", credentials: "include", body })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(res.status === 413 ? `The file is bigger than WhatsApp allows (${spec.limit})` : formatError(data.detail))
      const m = data as Media
      onMedia([m])
      setLibrary((prev) => [m, ...(prev ?? [])])
      choose(m)
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed")
    } finally {
      setBusy(false)
      if (input.current) input.current.value = ""
    }
  }

  const pickTab = (t: "upload" | "library" | "url") => {
    setTab(t)
    if (t === "url" && props.source !== "url") set({ source: "url" })
    if (t !== "url" && props.source === "url") set({ source: "file" })
  }

  return (
    <>
      <div className="flex flex-col gap-2.5">
        <span className={label}>{title}</span>
        {!linkOnly && <Segmented name="File source" value={tab} onPick={pickTab} options={[["upload", "Upload"], ["library", "Library"], ["url", "Link"]]} />}

        {file && tab !== "url" && <SelectedFile file={file} />}
        {props.source === "file" && props.media_id && !file && library !== null && (
          <div className="rounded-xl bg-[var(--op-warn-bg)] px-3 py-2 text-xs text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">The chosen file is gone. Upload or pick another.</div>
        )}

        {tab === "upload" && (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() => input.current?.click()}
              onDragOver={(e) => {
                if (!e.dataTransfer.types.includes("Files")) return
                e.preventDefault()
                setOver(true)
              }}
              onDragLeave={() => setOver(false)}
              onDrop={(e) => {
                e.preventDefault()
                setOver(false)
                const f = e.dataTransfer.files[0]
                if (f) void upload(f)
              }}
              className="flex cursor-pointer flex-col items-center gap-1.5 rounded-2xl border-[1.5px] border-dashed px-3.5 py-[22px] text-[var(--op-ink)] disabled:cursor-wait"
              style={{
                borderColor: over ? "#E2560F" : "#E2C3AE",
                background: "repeating-linear-gradient(135deg, rgba(237,190,156,0.16) 0 2px, rgba(255,255,255,0) 2px 9px), var(--op-peach-4)",
              }}
            >
              <span className="flex size-[38px] items-center justify-center rounded-full bg-[var(--op-card)] shadow-[0_1px_3px_rgba(20,20,20,0.1)]">
                <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M12 15V4.5M7.5 9 12 4.5 16.5 9M5 15.5v2.5A1.5 1.5 0 0 0 6.5 19.5h11a1.5 1.5 0 0 0 1.5-1.5v-2.5" /></svg>
              </span>
              <span className="text-[13px] font-semibold">{busy ? "Checking and uploading…" : <>Drop a file or <span className="text-[#C2410C]">browse</span></>}</span>
              <span className="text-center text-[11px] text-[var(--op-muted)]">{spec.types} · up to {spec.limit}</span>
            </button>
            <input ref={input} type="file" accept={spec.accept} className="hidden" onChange={(e) => e.target.files?.[0] && void upload(e.target.files[0])} />
          </>
        )}
        {error && <div role="alert" className="rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-xs text-[var(--op-bad)] shadow-[inset_0_0_0_1px_var(--op-bad-line)]">{error}</div>}

        {tab === "library" && (
          <div role="radiogroup" aria-label="Media library" className="flex max-h-[260px] flex-col gap-1.5 overflow-y-auto">
            {library === null && <span className={hint}>Loading files…</span>}
            {library?.length === 0 && <span className={hint}>Nothing uploaded yet. Files you upload for {kind} steps show up here.</span>}
            {library?.map((m) => {
              const on = props.source === "file" && props.media_id === m.id
              return (
                <button
                  key={m.id}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => choose(m)}
                  className={`flex cursor-pointer items-center gap-2.5 rounded-xl border-0 px-2.5 py-2 text-left ${on ? "bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1.5px_#E2560F]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1px_var(--op-line)]"}`}
                >
                  <Thumb file={m} />
                  <span className="flex min-w-0 flex-col"><span className="truncate text-[13px] font-semibold text-[var(--op-ink)]">{m.filename}</span><span className="text-[11px] text-[var(--op-muted)]">{fileMeta(m)}</span></span>
                </button>
              )
            })}
          </div>
        )}

        {tab === "url" && (
          <label className="flex flex-col gap-1.5">
            <span className="sr-only">Public file link</span>
            <input type="url" value={props.url} onChange={(e) => set({ url: e.target.value, source: "url" })} placeholder="https://cdn.yourstore.com/file" className={field} />
            <span className={hint}>
              {linkOnly
                ? "Must be a public HTTPS link: Meta takes this one only as a link, which WhatsApp downloads each time the step runs."
                : "Must be a public HTTPS link. WhatsApp downloads it each time the step runs, which Meta doesn’t recommend: uploading is faster and doesn’t depend on your server."}
            </span>
          </label>
        )}

        <div className="flex flex-wrap gap-1.5">
          <span className="rounded-md bg-[var(--op-chip)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-ink-2)]">{spec.types}</span>
          <span className="rounded-md bg-[var(--op-peach)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-rust-2)]">Max {spec.limit}</span>
        </div>
        <div className={hint}>
          {spec.note} Uploaded files are sent to WhatsApp once and reused for up to 30 days, then uploaded again automatically.
        </div>
        {kind === "audio" && props.voice && file && file.mime !== "audio/ogg" && (
          <div className="rounded-xl bg-[var(--op-warn-bg)] px-3 py-2 text-xs text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">Voice messages need an OGG file with the Opus codec. Upload one, or switch voice off.</div>
        )}
        {kind === "audio" && props.voice && file && file.mime === "audio/ogg" && file.size > 512 * 1024 && (
          <div className={hint}>Over 512 KB, so WhatsApp shows a download button instead of play.</div>
        )}
      </div>

      {!fileOnly && kind === "document" && (
        <label className="flex flex-col gap-1.5">
          <span className={label}>File name the customer sees {optional}</span>
          <input type="text" value={props.filename ?? ""} maxLength={240} onChange={(e) => set({ filename: e.target.value })} placeholder={file?.filename ?? "price_list.pdf"} className={field} />
          <span className={hint}>Keep the extension. WhatsApp picks the file icon from it.</span>
          {props.filename?.trim() && !/\.[A-Za-z0-9]{2,5}$/.test(props.filename.trim()) && (
            <span className="text-[11px] text-[var(--op-warn)]">No extension: WhatsApp will show a generic file icon.</span>
          )}
        </label>
      )}

      {fileOnly ? null : kind === "image" || kind === "video" || kind === "document" ? (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-baseline justify-between">
            <label htmlFor="op-caption" className={label}>Caption {optional}</label>
            <span className="text-[11px] text-[var(--op-muted)] tabular-nums">{(props.caption ?? "").length.toLocaleString("en-US")} / {CAPTION_MAX.toLocaleString("en-US")}</span>
          </div>
          <textarea
            id="op-caption"
            rows={3}
            value={props.caption ?? ""}
            maxLength={CAPTION_MAX}
            onChange={(e) => set({ caption: e.target.value })}
            placeholder="Add a caption. Formatting and variables work here too."
            className={`${field} resize-y py-2.5 leading-normal`}
          />
          <VariableChips onInsert={(v) => set({ caption: `${props.caption ?? ""}${v}`.slice(0, CAPTION_MAX) })} />
        </div>
      ) : (
        <div className="rounded-xl bg-[var(--op-chip)] px-[11px] py-[9px] text-xs leading-[1.45] text-[var(--op-ink-2)]">
          WhatsApp doesn’t allow a caption on {kind === "audio" ? "audio" : "stickers"}. Add a Text step after it if you need words.
        </div>
      )}
    </>
  )
}

function fileMeta(m: Media) {
  const type = m.mime.split("/")[1]?.replace("vnd.openxmlformats-officedocument.", "").split(".").pop()?.toUpperCase() ?? ""
  return [m.kind === "sticker" ? (m.animated ? "Animated" : "Static") : type, formatSize(m.size)].join(" · ")
}

function Thumb({ file }: { file: Media }) {
  if (file.kind === "image" || file.kind === "sticker") {
    return <img src={fileUrl(file.id)} alt="" loading="lazy" className="size-[34px] flex-none rounded-[9px] bg-[var(--op-chip)] object-cover" />
  }
  return <span className="size-[34px] flex-none rounded-[9px]" style={{ background: "repeating-linear-gradient(135deg, #F1CDB3 0 2px, #FFF5EE 2px 6px)" }} />
}

function SelectedFile({ file }: { file: Media }) {
  return (
    <div className="flex flex-col gap-2 rounded-2xl p-2.5 shadow-[inset_0_0_0_1px_var(--op-line-4)]">
      {(file.kind === "image" || file.kind === "sticker") && (
        <img src={fileUrl(file.id)} alt={file.filename} className="max-h-40 w-full rounded-xl bg-[var(--op-chip)] object-contain" />
      )}
      {file.kind === "video" && <video src={fileUrl(file.id)} controls preload="metadata" className="max-h-44 w-full rounded-xl bg-black" />}
      {file.kind === "audio" && <audio src={fileUrl(file.id)} controls preload="none" className="w-full" />}
      <div className="flex items-center gap-2">
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-ok)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" className="flex-none"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold">{file.filename}</span>
        <span className="flex-none text-[11px] text-[var(--op-muted)]">{fileMeta(file)}</span>
      </div>
    </div>
  )
}

// ---- Location ----

/** Coordinates from "lat, lng" or a full Google Maps link. */
export function parseCoordinates(text: string): [string, string] | null {
  const patterns = [
    /^\s*(-?\d{1,3}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$/,
    /!3d(-?\d{1,3}\.\d+)!4d(-?\d{1,3}\.\d+)/,
    /@(-?\d{1,3}\.\d+),(-?\d{1,3}\.\d+)/,
    /[?&](?:q|query|ll|destination)=(-?\d{1,3}(?:\.\d+)?)(?:,|%2C)\s*(-?\d{1,3}(?:\.\d+)?)/,
  ]
  for (const re of patterns) {
    const m = text.match(re)
    if (m && Math.abs(Number(m[1])) <= 90 && Math.abs(Number(m[2])) <= 180) return [m[1], m[2]]
  }
  return null
}

function LocationFields({ props, set }: { props: LocationProps; set: (p: Record<string, unknown>) => void }) {
  const [paste, setPaste] = useState("")
  const [pasteError, setPasteError] = useState("")
  const valid = /^-?\d{1,3}(\.\d+)?$/.test(props.latitude.trim()) && /^-?\d{1,3}(\.\d+)?$/.test(props.longitude.trim())

  const read = (text: string) => {
    setPaste(text)
    if (!text.trim()) return setPasteError("")
    const found = parseCoordinates(text)
    if (found) {
      set({ latitude: found[0], longitude: found[1] })
      setPaste("")
      setPasteError("")
    } else {
      setPasteError(/goo\.gl|maps\.app/.test(text) ? "Short links can’t be read here. Open it, then copy the full link from the address bar." : "No coordinates found. Paste “19.0596, 72.8295” or a full Google Maps link.")
    }
  }

  return (
    <div className="flex flex-col gap-2.5">
      <div
        className="relative h-[120px] overflow-hidden rounded-2xl shadow-[inset_0_0_0_1px_var(--op-line)]"
        style={{ background: "repeating-linear-gradient(0deg, rgba(214,199,188,0.35) 0 1px, transparent 1px 22px), repeating-linear-gradient(90deg, rgba(214,199,188,0.35) 0 1px, transparent 1px 22px), var(--op-peach-4)" }}
      >
        <svg aria-hidden="true" width="34" height="34" viewBox="0 0 24 24" className="absolute top-1/2 left-1/2 -mt-[30px] -ml-[17px]" style={{ opacity: valid ? 1 : 0.35 }}><path d="M12 22s7-6.5 7-12a7 7 0 0 0-14 0c0 5.5 7 12 7 12z" fill="#E2560F" /><circle cx="12" cy="10" r="2.6" fill="#FFFFFF" /></svg>
        {valid && (
          <a
            href={`https://www.google.com/maps/search/?api=1&query=${props.latitude.trim()},${props.longitude.trim()}`}
            target="_blank"
            rel="noreferrer"
            className="absolute right-2 bottom-2 flex min-h-8 items-center rounded-full bg-[var(--op-card)] px-3 text-xs font-semibold text-[var(--op-ink)] shadow-[0_1px_3px_rgba(20,20,20,0.12)]"
          >
            Check on Google Maps ↗
          </a>
        )}
      </div>
      <label className="flex flex-col gap-1.5">
        <span className={label}>Paste coordinates or a Maps link</span>
        <input type="text" value={paste} onChange={(e) => read(e.target.value)} placeholder="19.0596, 72.8295" className={field} />
        {pasteError && <span className="text-[11px] text-[var(--op-warn)]">{pasteError}</span>}
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label className="flex flex-col gap-[5px]"><span className={label}>Latitude {required}</span><input type="text" inputMode="decimal" value={props.latitude} onChange={(e) => set({ latitude: e.target.value })} placeholder="19.0596" className={field} /></label>
        <label className="flex flex-col gap-[5px]"><span className={label}>Longitude {required}</span><input type="text" inputMode="decimal" value={props.longitude} onChange={(e) => set({ longitude: e.target.value })} placeholder="72.8295" className={field} /></label>
      </div>
      <label className="flex flex-col gap-[5px]"><span className={label}>Place name {optional}</span><input type="text" value={props.name} maxLength={1000} onChange={(e) => set({ name: e.target.value })} placeholder="Acme Store, Bandra" className={field} /></label>
      <label className="flex flex-col gap-[5px]"><span className={label}>Address {optional}</span><input type="text" value={props.address} maxLength={1000} onChange={(e) => set({ address: e.target.value })} placeholder="Linking Rd, Bandra West, Mumbai 400050" className={field} /></label>
      <div className={hint}>Decimal degrees. The pin opens in the customer’s maps app.</div>
    </div>
  )
}

// ---- Contact cards ----

const PHONE_TYPES: [string, string][] = [["CELL", "Mobile"], ["WORK", "Work"], ["HOME", "Home"], ["MAIN", "Main"]]
const blankCard = (): ContactCard => ({ name: "", phones: [{ phone: "", type: "CELL", on_whatsapp: true }], emails: [], company: "", title: "", website: "", addresses: [], birthday: "" })

function ContactsFields({ props, set }: { props: ContactsProps; set: (p: Record<string, unknown>) => void }) {
  const update = (i: number, card: ContactCard) => set({ contacts: props.contacts.map((c, j) => (j === i ? card : c)) })
  return (
    <div className="flex flex-col gap-2.5">
      {props.contacts.map((c, i) => (
        <ContactEditor
          key={i}
          n={i + 1}
          card={c}
          onChange={(card) => update(i, card)}
          onRemove={props.contacts.length > 1 ? () => set({ contacts: props.contacts.filter((_, j) => j !== i) }) : undefined}
        />
      ))}
      <button
        type="button"
        onClick={() => set({ contacts: [...props.contacts, blankCard()] })}
        className="min-h-10 cursor-pointer rounded-full border-0 bg-[var(--op-chip)] text-[13px] font-semibold text-[var(--op-ink)]"
      >
        + Add another contact
      </button>
      <div className={hint}>Only the display name is required. Keep it to a few contacts per message.</div>
    </div>
  )
}

function ContactEditor({ n, card, onChange, onRemove }: { n: number; card: ContactCard; onChange: (c: ContactCard) => void; onRemove?: () => void }) {
  const [extra, setExtra] = useState({ title: !!card.title, address: card.addresses.length > 0, birthday: !!card.birthday })
  const put = (patch: Partial<ContactCard>) => onChange({ ...card, ...patch })
  const setPhone = (i: number, patch: Partial<ContactCard["phones"][number]>) => put({ phones: card.phones.map((p, j) => (j === i ? { ...p, ...patch } : p)) })
  const address = card.addresses[0] ?? { street: "", city: "", state: "", zip: "", country: "", type: "WORK" }
  const problem = contactProblem(card)
  const add = "min-h-8 cursor-pointer rounded-full border border-dashed border-[#E2C3AE] bg-[var(--op-peach-4)] px-2.5 text-[11px] font-semibold text-[var(--op-rust)]"

  return (
    <div className="flex flex-col gap-2.5 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line)]">
      <div className="flex items-center justify-between">
        <span className={label}>Contact {n}</span>
        {onRemove ? (
          <button type="button" onClick={onRemove} className="cursor-pointer border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--op-bad)]">Remove</button>
        ) : (
          <span className="text-[11px] text-[var(--op-muted)]">vCard</span>
        )}
      </div>
      <label className="flex flex-col gap-[5px]"><span className={label}>Display name {required}</span><input type="text" value={card.name} maxLength={200} onChange={(e) => put({ name: e.target.value })} placeholder="Acme Store Support" className={field} /></label>

      {card.phones.map((p, i) => (
        <div key={i} className="flex flex-col gap-1.5">
          <div className="grid grid-cols-[minmax(0,1fr)_92px] gap-2">
            <label className="flex flex-col gap-[5px]">
              <span className={label}>Phone {card.phones.length > 1 ? i + 1 : ""}</span>
              <input type="tel" value={p.phone} maxLength={32} onChange={(e) => setPhone(i, { phone: e.target.value })} placeholder="+91 98200 00000" className={field} />
            </label>
            <label className="flex flex-col gap-[5px]">
              <span className={label}>Type</span>
              <select value={p.type} onChange={(e) => setPhone(i, { type: e.target.value })} className={`${field} cursor-pointer px-2`}>
                {PHONE_TYPES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
              </select>
            </label>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              role="switch"
              aria-checked={p.on_whatsapp}
              onClick={() => setPhone(i, { on_whatsapp: !p.on_whatsapp })}
              title="WhatsApp shows Message and Save contact for a number on WhatsApp, and Invite to WhatsApp otherwise"
              className={`flex cursor-pointer items-center gap-1.5 rounded-full border-0 px-2.5 py-[3px] text-[11px] font-semibold ${p.on_whatsapp ? "bg-[var(--op-ok-bg)] text-[var(--op-ok)]" : "bg-[var(--op-chip)] text-[var(--op-ink-3)]"}`}
            >
              {p.on_whatsapp ? "✓ On WhatsApp · shows a Message button" : "Not on WhatsApp · shows Invite to WhatsApp"}
            </button>
            {card.phones.length > 1 && (
              <button type="button" onClick={() => put({ phones: card.phones.filter((_, j) => j !== i) })} aria-label={`Remove phone ${i + 1}`} className="cursor-pointer border-0 bg-transparent p-0 text-[13px] text-[var(--op-muted-2)]">×</button>
            )}
          </div>
        </div>
      ))}

      <label className="flex flex-col gap-[5px]">
        <span className={label}>Email</span>
        <input type="email" value={card.emails[0]?.email ?? ""} maxLength={320} onChange={(e) => put({ emails: [{ email: e.target.value, type: card.emails[0]?.type ?? "WORK" }, ...card.emails.slice(1)] })} placeholder="help@acme.store" className={field} />
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label className="flex flex-col gap-[5px]"><span className={label}>Company</span><input type="text" value={card.company} maxLength={200} onChange={(e) => put({ company: e.target.value })} className={field} /></label>
        <label className="flex flex-col gap-[5px]"><span className={label}>Website</span><input type="url" value={card.website} maxLength={500} onChange={(e) => put({ website: e.target.value })} placeholder="https://" className={field} /></label>
      </div>
      {extra.title && (
        <label className="flex flex-col gap-[5px]"><span className={label}>Job title</span><input type="text" value={card.title} maxLength={200} onChange={(e) => put({ title: e.target.value })} className={field} /></label>
      )}
      {extra.address && (
        <div className="flex flex-col gap-2">
          <span className={label}>Address</span>
          <input type="text" aria-label="Street" value={address.street} onChange={(e) => put({ addresses: [{ ...address, street: e.target.value }] })} placeholder="Street" className={field} />
          <div className="grid grid-cols-2 gap-2">
            <input type="text" aria-label="City" value={address.city} onChange={(e) => put({ addresses: [{ ...address, city: e.target.value }] })} placeholder="City" className={field} />
            <input type="text" aria-label="State" value={address.state} onChange={(e) => put({ addresses: [{ ...address, state: e.target.value }] })} placeholder="State" className={field} />
            <input type="text" aria-label="Postal code" value={address.zip} onChange={(e) => put({ addresses: [{ ...address, zip: e.target.value }] })} placeholder="Postal code" className={field} />
            <input type="text" aria-label="Country" value={address.country} onChange={(e) => put({ addresses: [{ ...address, country: e.target.value }] })} placeholder="Country" className={field} />
          </div>
        </div>
      )}
      {extra.birthday && (
        <label className="flex flex-col gap-[5px]"><span className={label}>Birthday</span><input type="date" value={card.birthday} onChange={(e) => put({ birthday: e.target.value })} className={field} /></label>
      )}
      <div className="flex flex-wrap gap-1.5">
        {card.phones.length < 10 && <button type="button" onClick={() => put({ phones: [...card.phones, { phone: "", type: "WORK", on_whatsapp: true }] })} className={add}>+ Phone</button>}
        {!extra.address && <button type="button" onClick={() => setExtra({ ...extra, address: true })} className={add}>+ Address</button>}
        {!extra.title && <button type="button" onClick={() => setExtra({ ...extra, title: true })} className={add}>+ Job title</button>}
        {!extra.birthday && <button type="button" onClick={() => setExtra({ ...extra, birthday: true })} className={add}>+ Birthday</button>}
      </div>
      {problem && card.name.trim() && <span className="text-[11px] text-[var(--op-warn)]">{problem.charAt(0).toUpperCase() + problem.slice(1)}</span>}
    </div>
  )
}
