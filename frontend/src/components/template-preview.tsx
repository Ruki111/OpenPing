// The one WhatsApp-style preview of a message template, used wherever a template is shown (templates
// list and builder, new broadcast, automation). It renders lib/template-preview's model, so every
// view shows the same parts in the same order.
import {
  ArrowLeftIcon,
  BuildingIcon,
  ClipboardListIcon,
  ClockIcon,
  CopyIcon,
  CornerUpLeftIcon,
  ExternalLinkIcon,
  FileIcon,
  ImageIcon,
  ListIcon,
  MapPinIcon,
  PhoneIcon,
  PlayIcon,
  ShoppingBagIcon,
  VideoIcon,
} from "lucide-react"
import { useState, type ReactNode } from "react"

import {
  previewModel,
  visibleButtons,
  type ButtonKind,
  type Inline,
  type PreviewButton,
  type PreviewHeader,
  type PreviewValues,
  type TemplateComponents,
} from "@/lib/template-preview"

type Props = {
  components: TemplateComponents | null | undefined
  /** Text to show in place of {{variables}}; unfilled ones stay as chips. */
  values?: PreviewValues
  /** The template builder: show placeholders for parts that haven't been written yet. */
  draft?: boolean
  /** Inside a phone mockup (the builder), or the bare chat (lists and side panels). */
  frame?: "chat" | "phone"
  /** Cut long bodies to a few lines, for grids of templates. */
  clamp?: boolean
  /** The way the inbox thread shows a sent campaign, instead of WhatsApp's own look. */
  inbox?: boolean
}

export function TemplatePreview({ components, values, draft = false, frame = "chat", clamp = false, inbox = false }: Props) {
  const m = previewModel(components, { values, draft })
  const chat = (
    <div className={`flex flex-col gap-2 p-2.5 ${inbox ? "op-wa-wall" : "bg-[var(--wa-chat)]"} ${frame === "phone" ? "min-h-[320px]" : "rounded-2xl"}`}>
      <div className={`w-full text-[13px] leading-[1.4] text-[var(--wa-ink)] shadow-[0_1px_0.5px_rgba(11,20,26,0.13)] ${inbox ? "op-bubble-out op-tail-out relative max-w-[90%] self-end rounded-lg rounded-tr-none bg-[var(--wa-out)]" : "max-w-[320px] self-start overflow-hidden rounded-[10px] rounded-tl-[3px] bg-[var(--wa-bubble)]"}`}>
        <div className="flex flex-col gap-1 p-1">
          {m.offer && (
            <div className="flex items-center gap-1.5 rounded-md bg-[var(--wa-code)] px-2 py-1.5 text-[12px]">
              <ClockIcon aria-hidden="true" className="size-3.5 flex-none text-[var(--wa-action)]" />
              <span dir="auto" className={`min-w-0 flex-1 truncate font-semibold ${m.offer.empty ? "text-[var(--wa-muted)]" : ""}`}>{m.offer.text}</span>
              {m.offer.expires && <span className="flex-none text-[11px] text-[var(--wa-muted)]">Ends in 02:14:59</span>}
            </div>
          )}
          {m.header && <Header header={m.header} draft={draft} />}
          <div className="px-1.5 pt-0.5">
            {m.bodyEmpty ? (
              <p className="m-0 text-[var(--wa-muted)]">{draft ? "Body text goes here." : "No body text"}</p>
            ) : (
              <p dir="auto" className={`m-0 break-words whitespace-pre-wrap [overflow-wrap:anywhere] ${clamp ? "line-clamp-6" : ""}`}>
                <Rich nodes={m.body} />
              </p>
            )}
            {m.footer && <p dir="auto" className="m-0 mt-1 text-[11.5px] break-words text-[var(--wa-muted)]">{m.footer}</p>}
            <p className="m-0 text-right text-[10px] leading-4 text-[var(--wa-muted)]">12:00</p>
          </div>
        </div>
        {m.callPermission && (
          <div className="flex items-center gap-2 border-t border-[var(--wa-line)] px-2.5 py-2 text-[12px] text-[var(--wa-muted)]">
            <PhoneIcon aria-hidden="true" className="size-3.5 flex-none" />
            Asks the contact for permission to call them
          </div>
        )}
        <Buttons buttons={m.buttons} />
      </div>

      {m.cards.length > 0 && (
        <div className="-mx-2.5 flex gap-2 overflow-x-auto px-2.5 pb-1">
          {m.cards.map((card, i) => (
            <div key={i} className={`flex w-[150px] flex-none flex-col overflow-hidden rounded-[10px] ${inbox ? "op-bubble-out bg-[var(--wa-out)]" : "bg-[var(--wa-bubble)]"} text-[12px] leading-[1.35] text-[var(--wa-ink)] shadow-[0_1px_0.5px_rgba(11,20,26,0.13)]`}>
              <div className="flex flex-col gap-1 p-1">
                {card.header && <Header header={card.header} draft={draft} small />}
                {card.product ? (
                  <p className="m-0 px-1 text-[var(--wa-muted)]">Product name · price</p>
                ) : card.body ? (
                  <p dir="auto" className="m-0 line-clamp-4 px-1 break-words whitespace-pre-wrap [overflow-wrap:anywhere]"><Rich nodes={card.body} /></p>
                ) : (
                  <p className="m-0 px-1 text-[var(--wa-muted)]">{draft ? `Card ${i + 1}` : "No card text"}</p>
                )}
              </div>
              <Buttons buttons={card.buttons} />
            </div>
          ))}
        </div>
      )}

      {(m.note || m.partial) && (
        <p className="m-0 px-0.5 text-[11px] leading-snug text-[var(--wa-muted)]">
          {[m.note, m.partial && "Some parts of this template can't be shown here."].filter(Boolean).join(" ")}
        </p>
      )}
    </div>
  )

  if (frame === "chat") return <div className={inbox ? "op-wa op-chat" : "op-wa"}>{chat}</div>

  return (
    <div className="op-wa mx-auto w-full max-w-[300px] rounded-[2.2rem] border-[6px] border-neutral-800 bg-neutral-800 shadow-xl">
      <div className="overflow-hidden rounded-[1.7rem]">
        <div className="flex items-center gap-2 bg-[var(--wa-bar)] px-3 py-2.5 text-[var(--wa-ink)]">
          <ArrowLeftIcon aria-hidden="true" className="size-4 shrink-0" />
          <div className="flex size-8 shrink-0 items-center justify-center rounded-full bg-[#6a7175] text-white">
            <BuildingIcon aria-hidden="true" className="size-4" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="m-0 truncate text-sm leading-tight font-semibold">Your business</p>
            <p className="m-0 truncate text-[10px] leading-tight text-[var(--wa-muted)]">online</p>
          </div>
          <VideoIcon aria-hidden="true" className="size-4 shrink-0" />
          <PhoneIcon aria-hidden="true" className="size-4 shrink-0" />
        </div>
        {chat}
      </div>
    </div>
  )
}

function Rich({ nodes }: { nodes: Inline[] }) {
  return nodes.map((node, i): ReactNode => {
    switch (node.kind) {
      case "text":
        return node.text
      case "var":
        if (node.text !== undefined) return <span key={i}>{node.text}</span>
        return (
          <span key={i} className="rounded bg-[var(--op-peach)] px-1 font-mono text-[11px] text-[var(--op-rust)]" title={node.label ? `{{${node.token}}}` : undefined}>
            {node.label ?? `{{${node.token}}}`}
          </span>
        )
      case "bold":
        return <strong key={i} className="font-semibold"><Rich nodes={node.children} /></strong>
      case "italic":
        return <em key={i}><Rich nodes={node.children} /></em>
      case "strike":
        return <s key={i}><Rich nodes={node.children} /></s>
      case "code":
        return <code key={i} className="rounded bg-[var(--wa-code)] px-1 font-mono text-[12px]"><Rich nodes={node.children} /></code>
      case "mono":
        return <span key={i} className="font-mono text-[12px]"><Rich nodes={node.children} /></span>
    }
  })
}

const MEDIA_ICONS = { IMAGE: ImageIcon, VIDEO: VideoIcon, DOCUMENT: FileIcon, LOCATION: MapPinIcon, PRODUCT: ShoppingBagIcon }

function Header({ header, draft, small = false }: { header: PreviewHeader; draft: boolean; small?: boolean }) {
  const [broken, setBroken] = useState<string | null>(null)

  if (header.kind === "text") {
    if (header.empty && !draft) return null
    return (
      <p dir="auto" className={`m-0 px-1.5 pt-1 font-semibold break-words [overflow-wrap:anywhere] ${header.empty ? "text-[var(--wa-muted)]" : ""}`}>
        {header.empty ? "Header text" : <Rich nodes={header.inline} />}
      </p>
    )
  }

  if (header.format === "DOCUMENT") {
    return (
      <div className="flex items-center gap-2 rounded-md bg-[var(--wa-media)] p-2">
        <FileIcon aria-hidden="true" className="size-6 flex-none text-[var(--wa-media-ink)]" />
        <span className="min-w-0 truncate text-xs text-[var(--wa-muted)]">{header.name ?? "Document"}</span>
      </div>
    )
  }

  const height = small ? "h-20" : "h-32"
  // Sample links from Meta expire, so a broken image falls back to the placeholder.
  if (header.format === "IMAGE" && header.url && broken !== header.url) {
    return <img src={header.url} alt="" loading="lazy" onError={() => setBroken(header.url ?? null)} className={`${height} w-full rounded-md bg-[var(--wa-media)] object-cover`} />
  }

  const Icon = header.format === "VIDEO" ? PlayIcon : MEDIA_ICONS[header.format]
  return (
    <div className={`flex ${height} flex-col items-center justify-center gap-1 rounded-md bg-[var(--wa-media)]`}>
      <Icon aria-hidden="true" className="size-8 text-[var(--wa-media-ink)]" />
      {header.name && <span className="max-w-full truncate px-2 text-[11px] text-[var(--wa-muted)]">{header.name}</span>}
    </div>
  )
}

const BUTTON_ICONS: Record<ButtonKind, typeof CopyIcon> = {
  reply: CornerUpLeftIcon,
  link: ExternalLinkIcon,
  phone: PhoneIcon,
  copy: CopyIcon,
  flow: ClipboardListIcon,
  catalog: ShoppingBagIcon,
  list: ListIcon,
}

function Buttons({ buttons }: { buttons: PreviewButton[] }) {
  if (!buttons.length) return null
  return (
    <div className="flex flex-col">
      {visibleButtons(buttons).map((b, i) => {
        const Icon = BUTTON_ICONS[b.kind]
        return (
          <div key={i} className={`flex min-w-0 items-center justify-center gap-1.5 border-t border-[var(--wa-line)] px-2 py-2 text-[13px] font-medium ${b.empty ? "text-[var(--wa-muted)]" : "text-[var(--wa-action)]"}`}>
            <Icon aria-hidden="true" className="size-3.5 flex-none" />
            <span dir="auto" className="truncate">{b.label}</span>
          </div>
        )
      })}
    </div>
  )
}
