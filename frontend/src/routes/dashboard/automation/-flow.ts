// Flow builder types and helpers. The node catalog (GET /flows/node-catalog) is the source of
// truth for node kinds, ports and default properties; the panels here only render them.
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import type { TemplateComponents } from "@/lib/template-preview"

export type FlowNode = { id: string; type: string; position: { x: number; y: number }; properties: Record<string, unknown> }
export type FlowEdge = { id: string; source: string; source_port: string; target: string }
export type Graph = { nodes: FlowNode[]; edges: FlowEdge[] }
export type Problem = { node_id: string | null; message: string }
export type Flow = {
  id: string
  name: string
  status: "draft" | "live"
  graph: Graph
  problems: Problem[]
  updated_at: string
}
export type CatalogEntry = {
  kind: "trigger" | "action"
  label: string
  group: "triggers" | "messages" | "interactive" | "templates"
  /** "session" steps only deliver within 24 hours of the contact's last message. */
  window: "any" | "session"
  /** Shown next to the step in the library, e.g. "24h" or a requirement like "Catalog". */
  tag: string
  /** It can wait for the contact's reply, and then has a port per answer (see portsOf). */
  waits: boolean
  /** Ports for the step's default settings. */
  outputs: string[]
  defaults: Record<string, unknown>
}
export type Catalog = Record<string, CatalogEntry>

export type MatchMode = "exact" | "contains" | "starts" | "regex"
export type Source = "text" | "button_reply" | "list_reply" | "media_caption"
export type KeywordProps = {
  keywords: string[]
  match_mode: MatchMode
  whole_words: boolean
  ignore_case_accents: boolean
  ignore_spaces_emoji: boolean
  look_in: Source[]
  /** "After a pause" before the first step. */
  pause?: Pause | null
}
// ---- Template steps (API: node_catalog.py SendTemplateMessageProperties) ----
export type TemplateType = "STANDARD" | "AUTHENTICATION" | "CAROUSEL" | "LIMITED_TIME_OFFER" | "CATALOG" | "MPM" | "SPM" | "CALL_PERMISSION_REQUEST"
/** What fills one {{token}} of the template's text. */
export type TemplateValue = { token: string; value: string }
export type TemplateMedia = { format: "image" | "video" | "document"; source: "file" | "url"; media_id: string | null; url: string; filename: string }
export type TemplateLocation = { latitude: string; longitude: string; name: string; address: string }
/** A button that takes a value when sent; index is its place among the template's buttons. */
export type TemplateButton = { index: number; type: "quick_reply" | "url" | "copy_code"; label: string; value: string }
export type TemplateCard = {
  format: "image" | "video" | "product"
  media_url: string
  product: CatalogProduct | null
  body: TemplateValue[]
  buttons: TemplateButton[]
}
export type OfferEnds = "" | "12h" | "24h" | "48h" | "date"
export type TemplateProps = {
  template_name: string
  language_code: string
  template_type: TemplateType
  header: TemplateValue[]
  header_media: TemplateMedia | null
  header_location: TemplateLocation | null
  body: TemplateValue[]
  buttons: TemplateButton[]
  cards: TemplateCard[]
  catalog_id: string
  product: CatalogProduct | null
  thumbnail: CatalogProduct | null
  sections: ProductSection[]
  offer_ends: OfferEnds
  offer_ends_at: string
  wait_for_reply: boolean
  reply_timeout: WaitTimeout
  save_as: string
  pause?: Pause | null
  /** One-time passwords only. */
  code_source?: "generate" | "variable"
  code_length?: "4" | "6" | "8"
  code?: string
}

/** "After a pause": how long the run waits after this step is sent (node_catalog.py Pause). */
export type PauseUnit = "minutes" | "hours" | "days"
export type Pause = { amount: number; unit: PauseUnit }
/** The longest pause, in minutes (PAUSE_MAX in the API: 30 days). */
export const PAUSE_MAX_MINUTES = 30 * 24 * 60
const PAUSE_MINUTES: Record<PauseUnit, number> = { minutes: 1, hours: 60, days: 24 * 60 }
export const pauseMinutes = (p: Pause) => p.amount * PAUSE_MINUTES[p.unit]
/** "2 hours", "1 day". */
export const pauseText = (p: Pause) => `${p.amount} ${p.amount === 1 ? p.unit.slice(0, -1) : p.unit}`

export type WindowFallback = "template" | "skip" | "error"
/** Settings every session message step shares. */
export type SessionProps = {
  /** Set only when the step goes on "After a pause"; a step that waits for a reply has none. */
  pause?: Pause | null
  reply_to_trigger: boolean
  if_window_closed: WindowFallback
  fallback_template: TemplateProps
}
export type TextProps = SessionProps & { text: string; preview_url: boolean }
export type MediaProps = SessionProps & {
  source: "file" | "url"
  media_id: string | null
  url: string
  caption?: string
  filename?: string
  voice?: boolean
}
export type LocationProps = SessionProps & { latitude: string; longitude: string; name: string; address: string }
export type ContactPhone = { phone: string; type: string; on_whatsapp: boolean }
export type ContactEmail = { email: string; type: string }
export type ContactAddress = { street: string; city: string; state: string; zip: string; country: string; type: string }
export type ContactCard = {
  name: string
  phones: ContactPhone[]
  emails: ContactEmail[]
  company: string
  title: string
  website: string
  addresses: ContactAddress[]
  birthday: string
}
export type ContactsProps = SessionProps & { contacts: ContactCard[] }

// ---- Interactive steps (API: node_catalog.py) ----
export type WaitTimeout = "30m" | "1h" | "4h" | "23h"
/** save_as keeps the reply for later steps as {{vars.<save_as>}}. */
export type WaitingProps = SessionProps & { wait_for_reply: boolean; reply_timeout: WaitTimeout; save_as: string }
export type QuestionProps = WaitingProps & { text: string }
export type HeaderType = "none" | "text" | "image" | "video" | "document"
export type InteractiveHeader = { type: HeaderType; text: string; source: "file" | "url"; media_id: string | null; url: string }
export type ReplyButton = { key: string; title: string; id: string }
export type ButtonsProps = WaitingProps & { header: InteractiveHeader; body: string; footer: string; buttons: ReplyButton[] }
export type ListRow = { key: string; section: string; title: string; description: string; id: string }
export type ListProps = WaitingProps & { header_text: string; body: string; footer: string; button: string; rows: ListRow[] }
export type CtaUrlProps = SessionProps & { header: InteractiveHeader; body: string; footer: string; label: string; url: string }
export type LocationRequestProps = WaitingProps & { body: string }
export type FlowPrefill = { field: string; value: string }
export type FlowProps = WaitingProps & {
  flow_id: string
  flow_name: string
  mode: "published" | "draft"
  screen: string
  cta: string
  prefill: FlowPrefill[]
  header_text: string
  body: string
  footer: string
  /** Fields the Flow sends back, listed so later steps can pick them. */
  reply_fields: string[]
}
export type CarouselCard = { key: string; media_type: "image" | "video"; media_url: string; text: string; button_label: string; url: string; reply_id: string }
export type MediaCarouselProps = SessionProps & { body: string; button_type: "url" | "reply"; cards: CarouselCard[] }
export type CatalogProduct = { retailer_id: string; name: string }
export type ProductProps = SessionProps & { catalog_id: string; product: CatalogProduct | null; body: string; footer: string }
export type ProductSection = { key: string; title: string; products: CatalogProduct[] }
export type ProductListProps = SessionProps & { catalog_id: string; header_text: string; body: string; footer: string; sections: ProductSection[] }
export type CatalogProps = SessionProps & { body: string; footer: string; thumbnail: CatalogProduct | null }
export type ProductCarouselProps = SessionProps & { catalog_id: string; body: string; products: CatalogProduct[] }
export type AddressRequestProps = WaitingProps & { header_text: string; body: string; footer: string; prefill_name: boolean; prefill_phone: boolean }

/** From GET /flows/meta/*: the account's WhatsApp Flows and connected catalogs. */
export type WhatsAppFlow = { id: string; name: string; status: string }
export type MetaCatalog = { id: string; name: string; product_count: number | null }
export type MetaProduct = { retailer_id: string; name: string; price: string; image_url: string; availability: string }

/** The node's output ports; mirrors CatalogNode.ports in the API. Waiting steps have one per
 *  expected answer (keyed by the button's or row's stable key), then other, timeout and error. */
export function portsOf(n: FlowNode, catalog: Catalog): string[] {
  const entry = catalog[n.type]
  if (!entry) return ["out"]
  if (entry.group === "templates") return templatePorts(n.type, n.properties as TemplateProps)
  if (!entry.waits) return entry.outputs
  const p = n.properties as WaitingProps
  // A question always waits, and any reply answers it.
  if (n.type === "send_question") return ["answered", "timeout", "error"]
  if (!p.wait_for_reply) return ["out", "error"]
  const answers =
    n.type === "send_buttons" ? (n.properties as ButtonsProps).buttons.map((b) => b.key)
    : n.type === "send_list" ? (n.properties as ListProps).rows.map((r) => r.key)
    : n.type === "send_location_request" ? ["shared"]
    : ["submitted"]
  return [...answers, "other", "timeout", "error"]
}

/** A template's quick replies; every carousel card has the same buttons, so the first card's count. */
export function quickReplies(p: TemplateProps): TemplateButton[] {
  return [...p.buttons, ...(p.cards[0]?.buttons ?? [])].filter((b) => b.type === "quick_reply")
}

/** Mirrors SendTemplateMessageProperties.ports: a port per quick reply (or call permission
 *  answer) while it waits, otherwise Sent and Not sent. */
function templatePorts(type: string, p: TemplateProps): string[] {
  const answers =
    type === "send_template_call_permission" ? ["allowed", "declined"]
    : type === "send_template_otp" ? []
    : [...new Set(quickReplies(p).map((b) => `qr${b.index}`))]
  return p.wait_for_reply && answers.length ? [...answers, "other", "timeout", "error"] : ["out", "error"]
}

/** What a port is called on the canvas. */
export function portLabel(n: FlowNode, port: string): string {
  const fixed: Record<string, string> = {
    out: "Sent", error: "Not sent", other: "Other reply", timeout: "No reply", shared: "Shared", submitted: "Submitted", answered: "Answered",
    allowed: "Allowed", declined: "Declined",
  }
  if (fixed[port]) return fixed[port]
  if (port.startsWith("qr") && Array.isArray((n.properties as Partial<TemplateProps>).buttons)) {
    return quickReplies(n.properties as TemplateProps).find((b) => `qr${b.index}` === port)?.label || "Quick reply"
  }
  if (n.type === "send_buttons") {
    const bs = (n.properties as ButtonsProps).buttons
    const i = bs.findIndex((b) => b.key === port)
    return bs[i]?.title.trim() || `Button ${i + 1}`
  }
  if (n.type === "send_list") {
    const rows = (n.properties as ListProps).rows
    const i = rows.findIndex((r) => r.key === port)
    return rows[i]?.title.trim() || `Row ${i + 1}`
  }
  return port
}

export type MediaKind = "image" | "video" | "audio" | "document" | "sticker"
/** A file in the flow media library (GET /flows/media). */
export type Media = { id: string; kind: MediaKind; mime: string; filename: string; size: number; animated: boolean; created_at: string }

export const MEDIA_NODES: Record<string, MediaKind> = {
  send_image: "image",
  send_video: "video",
  send_audio: "audio",
  send_document: "document",
  send_sticker: "sticker",
}

/** What WhatsApp accepts per kind (Cloud API supported media types). The API checks files on upload. */
export const MEDIA_SPECS: Record<MediaKind, {
  accept: string
  types: string
  limit: string
  note: string
  /** Kinds the API converts on upload: any image works, so an upload shows only this size limit.
   *  A link isn't converted, so the Link tab still shows the types and limit above. */
  upload?: string
}> = {
  image: { accept: "image/*,.heic,.heif,.avif", types: "JPEG or PNG", limit: "5 MB", note: "Images must be 8-bit RGB or RGBA.", upload: "25 MB" },
  video: {
    accept: "video/mp4,video/3gpp",
    types: "MP4 or 3GP",
    limit: "16 MB",
    note: "H.264 video with AAC audio (one audio track or none). The Main or Baseline profile without B-frames plays best on Android.",
  },
  audio: {
    accept: "audio/aac,audio/amr,audio/mpeg,audio/mp4,audio/ogg,.m4a,.amr,.opus",
    types: "AAC, AMR, MP3, M4A or OGG",
    limit: "16 MB",
    note: "OGG files must use the Opus codec with mono audio.",
  },
  document: {
    accept: ".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt",
    types: "PDF, Word, Excel, PowerPoint or TXT",
    limit: "100 MB",
    note: "",
  },
  sticker: {
    accept: "image/*,.heic,.heif,.avif",
    upload: "25 MB",
    types: "WebP, 512 × 512 px",
    limit: "100 KB static, 500 KB animated",
    note: "Animated or static is read from the file.",
  },
}

/** Variables text and captions can use; {{name|fallback}} sends the fallback when there's no value. */
export const VARIABLES: [string, string][] = [
  ["contact.first_name", "First name"],
  ["contact.name", "Full name"],
  ["contact.phone", "Phone"],
  ["trigger.text", "Their message"],
]
export const SAVE_AS_MAX = 32
export const TEXT_MAX = 4096
export const CAPTION_MAX = 1024

export function isSession(catalog: Catalog, type: string) {
  return catalog[type]?.window === "session"
}
export type Template = {
  id: string
  name: string
  category: string
  language: string
  status: string
  components: TemplateComponents | null
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    credentials: "include",
    ...init,
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
  })
  if (res.status === 204) return undefined as T
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(formatError(data.detail))
  return data as T
}

export const ICONS: Record<string, string> = {
  keyword_trigger: "M13 3 5 13.5h6l-1 7.5 8-10.5h-6z",
  send_question: "M12 3.5a8.5 8.5 0 1 1-4.3 15.8L3.5 20.5l1.2-4.2A8.5 8.5 0 0 1 12 3.5zM9.8 9.6a2.3 2.3 0 1 1 3.2 2.1c-.6.3-1 .8-1 1.4v.4M12 16.3h.01",
  send_buttons:
    "M6 4.5h12a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM6 13.5h3a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM15 13.5h3a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2z",
  send_list: "M8.5 6.5h11M8.5 12h11M8.5 17.5h11M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01",
  send_cta_url: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  send_location_request: "M12 3.5v3M12 17.5v3M3.5 12h3M17.5 12h3M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8z",
  send_flow: "M6 3.5h12a1.5 1.5 0 0 1 1.5 1.5v14a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 19V5A1.5 1.5 0 0 1 6 3.5zM8 8h8M8 12h8M8 16h4",
  send_media_carousel: "M7 5h10a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 17 19H7a1.5 1.5 0 0 1-1.5-1.5v-11A1.5 1.5 0 0 1 7 5zM2.5 7.5v9M21.5 7.5v9",
  send_product: "M5 8h14l-1 12H6zM9 8V6.5a3 3 0 0 1 6 0V8",
  send_product_list:
    "M5.5 4h4a1.5 1.5 0 0 1 1.5 1.5v4A1.5 1.5 0 0 1 9.5 11h-4A1.5 1.5 0 0 1 4 9.5v-4A1.5 1.5 0 0 1 5.5 4zM14.5 4h4A1.5 1.5 0 0 1 20 5.5v4a1.5 1.5 0 0 1-1.5 1.5h-4A1.5 1.5 0 0 1 13 9.5v-4A1.5 1.5 0 0 1 14.5 4zM5.5 13h4a1.5 1.5 0 0 1 1.5 1.5v4A1.5 1.5 0 0 1 9.5 20h-4A1.5 1.5 0 0 1 4 18.5v-4A1.5 1.5 0 0 1 5.5 13zM14.5 13h4a1.5 1.5 0 0 1 1.5 1.5v4a1.5 1.5 0 0 1-1.5 1.5h-4a1.5 1.5 0 0 1-1.5-1.5v-4a1.5 1.5 0 0 1 1.5-1.5z",
  send_catalog: "M4.5 9.5 6 4.5h12l1.5 5M4.5 9.5a2.5 2.5 0 0 0 5 0 2.5 2.5 0 0 0 5 0 2.5 2.5 0 0 0 5 0M5.5 12v7.5h13V12M10 19.5v-4h4v4",
  send_product_carousel: "M3.5 9h9l-.8 10.5H4.3zM6 9V7.5a2 2 0 0 1 4 0V9M14.5 7h6l-.8 9.5h-4M16 7V5.5a1.5 1.5 0 0 1 3 0V7",
  send_address_request: "M4 10.5 12 4l8 6.5V20H4zM9.5 20v-5h5v5",
  send_text: "M5 6.5h14M5 11h14M5 15.5h9",
  send_image: "M6 4h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM4 16l4.5-4.5 4 4 2.5-2.5L20 18M15.5 8.5h.01",
  send_video: "M5 6h10a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2zM17 10.5l4-2.5v8l-4-2.5",
  send_audio: "M12 4a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V7a3 3 0 0 1 3-3zM6 11.5a6 6 0 0 0 12 0M12 17.5V20",
  send_document: "M7 3.5h7l4.5 4.5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1v-15.5a1 1 0 0 1 1-1zM14 3.5V8h4.5",
  send_sticker: "M20 12a8 8 0 1 1-8-8h1.5L20 10.5zM13.5 4v4a2.5 2.5 0 0 0 2.5 2.5h4M9 14.5c1.6 1.4 4.4 1.4 6 0",
  send_location: "M12 21s6.5-6 6.5-11a6.5 6.5 0 0 0-13 0c0 5 6.5 11 6.5 11zM12 7.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z",
  send_contacts:
    "M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM9 9a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM6 16.5c.6-1.4 1.7-2 3-2s2.4.6 3 2M14.5 10h3.5M14.5 13.5h3.5",
  send_template_message:
    "M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4",
  send_template_carousel: "M7 5h10a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 17 19H7a1.5 1.5 0 0 1-1.5-1.5v-11A1.5 1.5 0 0 1 7 5zM2.5 7.5v9M21.5 7.5v9",
  send_template_offer: "M12 7a7 7 0 1 1 0 14 7 7 0 0 1 0-14zM12 10.5V14l2 1.5M9.5 3h5M12 3v4",
  send_template_coupon:
    "M4 7.5A1.5 1.5 0 0 1 5.5 6h13A1.5 1.5 0 0 1 20 7.5V10a2 2 0 0 0 0 4v2.5a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 16.5V14a2 2 0 0 0 0-4zM14 6v2.5M14 11v2M14 15.5V18",
  send_template_products: "M4.5 9.5 6 4.5h12l1.5 5M4.5 9.5a2.5 2.5 0 0 0 5 0 2.5 2.5 0 0 0 5 0 2.5 2.5 0 0 0 5 0M5.5 12v7.5h13V12M10 19.5v-4h4v4",
  send_template_call_permission: "M6.5 4h3l1.5 4-2 1.5a10 10 0 0 0 5.5 5.5l1.5-2 4 1.5v3a2 2 0 0 1-2 2A15 15 0 0 1 4.5 6a2 2 0 0 1 2-2z",
  send_template_otp: "M7 10V8a5 5 0 0 1 10 0v2M6 10h12a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 18 20H6a1.5 1.5 0 0 1-1.5-1.5v-7A1.5 1.5 0 0 1 6 10zM12 14v2.5",
}

/** Icon tile colours: trigger gradient, session messages peach, templates dark rust. */
export function tileStyle(entry: CatalogEntry | undefined): { background: string; ink: string; radius: number } {
  if (entry?.kind === "trigger") return { background: "linear-gradient(150deg, #C8470B, #7C2D12)", ink: "#FFFFFF", radius: 15 }
  if (entry?.window === "session") return { background: "var(--op-peach)", ink: "var(--op-rust)", radius: 15 }
  return { background: "#7C2D12", ink: "#FFFFFF", radius: 9 }
}

const KB = 1024
export function formatSize(bytes: number) {
  if (bytes < KB * KB) return `${Math.max(1, Math.round(bytes / KB))} KB`
  return `${(bytes / KB / KB).toFixed(bytes < 10 * KB * KB ? 1 : 0)} MB`
}

export const NODE_W = 260

/** Cards widen so many labelled ports (one per button or row) stay readable. */
export function nodeWidth(n: FlowNode, catalog: Catalog) {
  return Math.max(NODE_W, portsOf(n, catalog).length * 88)
}

export function newId(prefix: string) {
  return `${prefix}_${Math.random().toString(36).slice(2, 9)}`
}

/** A fresh flow: just the keyword trigger, waiting for its keywords. */
/** The builder's address for a flow that doesn't exist until its first save. Real ids are UUIDs. */
export const NEW_FLOW = "new"

export function starterGraph(catalog: Catalog): Graph {
  return { nodes: [{ id: "trigger", type: "keyword_trigger", position: { x: 0, y: 0 }, properties: { ...catalog.keyword_trigger.defaults } }], edges: [] }
}

/** A contact card's first problem, shown under that card while editing. */
export function contactProblem(c: ContactCard): string | null {
  if (!c.name.trim()) return "add a display name"
  const bad = c.phones.find((p) => p.phone.trim() && !/^\d{7,15}$/.test(p.phone.replace(/\D/g, "")))
  if (bad) return `“${bad.phone}” isn't a full phone number with country code`
  if (c.emails.some((e) => e.email.trim() && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(e.email.trim()))) return "check the email address"
  if (c.birthday && Number.isNaN(Date.parse(`${c.birthday}T00:00:00Z`))) return "birthday must be a real date"
  return null
}

/** What still blocks going live, from POST /flows/check: the API's own rules, so the builder and
 *  the go-live check never disagree. Keyed by node id; graph-wide problems under "". */
export async function checkGraph(graph: Graph): Promise<Map<string, string>> {
  const out = new Map<string, string>()
  try {
    const found = await api<{ node_id: string | null; message: string; text?: string }[]>("/flows/check", {
      method: "POST",
      body: JSON.stringify(graph),
    })
    for (const p of found) if (!out.has(p.node_id ?? "")) out.set(p.node_id ?? "", p.text ?? p.message)
  } catch (e) {
    out.set("", e instanceof Error ? e.message : "The flow could not be checked")
  }
  return out
}

const VARIABLE = /\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g

export function variableTokens(text?: string | null): string[] {
  return [...new Set([...(text ?? "").matchAll(VARIABLE)].map((m) => m[1]))]
}
