// Turns a stored template's `components` (the JSONB blob the API returns) into a preview model:
// which parts a WhatsApp bubble shows, in what order, with the text already parsed. Every view
// renders this model through components/template-preview.tsx, so they all show the same thing.
// Pure and React-free so it can be tested on its own.

import type { StoredTemplate, TemplateType } from "../stores/template-builder"

export type TemplateComponents = NonNullable<StoredTemplate["components"]> & { unsupported?: unknown[] }

/** A value shown in place of {{token}}: literal text, or a label for something filled per contact. */
export type PreviewValue = string | { label: string }

export type PreviewValues = {
  header?: Record<string, PreviewValue>
  body?: Record<string, PreviewValue>
  /** The media actually being sent, when the view knows it (a public URL, an uploaded file name). */
  media?: { url?: string; name?: string }
}

/** Inline text after WhatsApp formatting: *bold*, _italic_, ~strike~, `code`, ```monospace```. */
export type Inline =
  | { kind: "text"; text: string }
  | { kind: "var"; token: string; text?: string; label?: string }
  | { kind: "bold" | "italic" | "strike" | "code" | "mono"; children: Inline[] }

export type MediaFormat = "IMAGE" | "VIDEO" | "DOCUMENT" | "LOCATION" | "PRODUCT"

export type PreviewHeader =
  | { kind: "text"; inline: Inline[]; empty: boolean }
  | { kind: "media"; format: MediaFormat; url?: string; name?: string }

export type ButtonKind = "reply" | "link" | "phone" | "copy" | "flow" | "catalog" | "list"

export type PreviewButton = { kind: ButtonKind; label: string; empty: boolean }

export type PreviewCard = {
  header: PreviewHeader | null
  body: Inline[] | null
  product: boolean
  buttons: PreviewButton[]
}

export type PreviewModel = {
  type: TemplateType
  offer: { text: string; empty: boolean; expires: boolean } | null
  header: PreviewHeader | null
  body: Inline[]
  bodyEmpty: boolean
  footer: string | null
  buttons: PreviewButton[]
  cards: PreviewCard[]
  callPermission: boolean
  note: string | null
  partial: boolean
}

const VARIABLE = /\{\{\s*([A-Za-z0-9_]+)\s*\}\}/y
const MARKERS: Record<string, "bold" | "italic" | "strike" | "code"> = { "*": "bold", _: "italic", "~": "strike", "`": "code" }
const SPACE = /\s/
// A marker opens or closes only next to the start/end of text, whitespace or punctuation, the same
// rule WhatsApp uses: "2*3*4" stays as typed while "*sale*" turns bold.
const EDGE = /[\s\p{P}\p{S}]/u

function variableAt(text: string, i: number): RegExpExecArray | null {
  VARIABLE.lastIndex = i
  return VARIABLE.exec(text)
}

function fill(token: string, values?: Record<string, PreviewValue>): Inline {
  const value = values?.[token]
  if (typeof value === "string" && value.trim()) return { kind: "var", token, text: value }
  if (value && typeof value === "object" && value.label) return { kind: "var", token, label: value.label }
  return { kind: "var", token }
}

// Plain text with {{tokens}} split out; used inside monospace and code, which don't format.
function plain(text: string, values?: Record<string, PreviewValue>): Inline[] {
  const out: Inline[] = []
  let buffer = ""
  for (let i = 0; i < text.length; ) {
    const match = variableAt(text, i)
    if (match) {
      if (buffer) out.push({ kind: "text", text: buffer })
      buffer = ""
      out.push(fill(match[1], values))
      i += match[0].length
    } else {
      buffer += text[i++]
    }
  }
  if (buffer) out.push({ kind: "text", text: buffer })
  return out
}

// Where the marker opened at `open` closes, or -1. {{tokens}} are skipped whole, so the "_" in
// {{first_name}} never closes an italic.
function closing(text: string, open: number, marker: string): number {
  for (let j = open + 2; j < text.length; j++) {
    const match = variableAt(text, j)
    if (match) {
      j += match[0].length - 1
      continue
    }
    const c = text[j]
    if (c === "\n" && marker !== "`") return -1
    if (c === marker && !SPACE.test(text[j - 1]) && (j + 1 === text.length || EDGE.test(text[j + 1]))) return j
  }
  return -1
}

export function parseInline(text: string, values?: Record<string, PreviewValue>): Inline[] {
  const out: Inline[] = []
  let buffer = ""
  const flush = () => {
    if (buffer) out.push({ kind: "text", text: buffer })
    buffer = ""
  }

  for (let i = 0; i < text.length; ) {
    const match = variableAt(text, i)
    if (match) {
      flush()
      out.push(fill(match[1], values))
      i += match[0].length
      continue
    }

    if (text.startsWith("```", i)) {
      const end = text.indexOf("```", i + 3)
      if (end > i + 3) {
        flush()
        out.push({ kind: "mono", children: plain(text.slice(i + 3, end), values) })
        i = end + 3
        continue
      }
    }

    const c = text[i]
    const kind = MARKERS[c]
    const next = text[i + 1]
    if (kind && (i === 0 || EDGE.test(text[i - 1])) && next !== undefined && !SPACE.test(next) && next !== c) {
      const end = closing(text, i, c)
      if (end > i + 1) {
        flush()
        const inner = text.slice(i + 1, end)
        out.push({ kind, children: kind === "code" ? plain(inner, values) : parseInline(inner, values) })
        i = end + 1
        continue
      }
    }

    buffer += c
    i++
  }
  flush()
  return out
}

// blob: is a file the user just picked; it only ever exists in their own browser.
const isUrl = (value: unknown): value is string => typeof value === "string" && /^(https?:\/\/|blob:)/i.test(value.trim())

const MEDIA = new Set<string>(["IMAGE", "VIDEO", "DOCUMENT", "LOCATION", "PRODUCT"])

// An upload handle isn't viewable, so the builder records the picked image against it here.
// ponytail: object URLs are never revoked and are lost on reload; a page only makes a few.
export const samplePreviews = new Map<string, string>()

function header(
  raw: { format?: string | null; text?: string | null; example?: string | null; sample_url?: string | null } | null | undefined,
  values: PreviewValues | undefined,
): PreviewHeader | null {
  const format = String(raw?.format ?? "").toUpperCase()
  if (format === "TEXT") {
    const text = raw?.text ?? ""
    return { kind: "text", inline: parseInline(text, values?.header), empty: !text.trim() }
  }
  if (!MEDIA.has(format)) return null
  // The sample uploaded for Meta's review comes back from sync as a CDN link; a handle with no
  // picked image to show falls back to the placeholder.
  const sent = values?.media?.url
  const sample = raw?.sample_url || raw?.example
  const url = isUrl(sent) ? sent.trim() : isUrl(sample) ? sample.trim() : samplePreviews.get(sample ?? "")
  return { kind: "media", format: format as MediaFormat, url, name: values?.media?.name?.trim() || undefined }
}

const BUTTONS: Record<string, { kind: ButtonKind; fallback: string }> = {
  QUICK_REPLY: { kind: "reply", fallback: "Quick reply" },
  URL: { kind: "link", fallback: "Visit website" },
  PHONE_NUMBER: { kind: "phone", fallback: "Call" },
  VOICE_CALL: { kind: "phone", fallback: "Call on WhatsApp" },
  COPY_CODE: { kind: "copy", fallback: "Copy offer code" },
  FLOW: { kind: "flow", fallback: "Open form" },
}

// Meta adds these buttons itself, with wording the business can't change.
const FIXED: Partial<Record<TemplateType, string>> = { CATALOG: "View catalog", MPM: "View items", SPM: "View" }

function button(raw: { type?: string; text?: string | null }, draft: boolean): PreviewButton {
  const spec = BUTTONS[String(raw.type ?? "").toUpperCase()] ?? { kind: "reply" as const, fallback: "Button" }
  // WhatsApp writes the copy-code label itself.
  if (spec.kind === "copy") return { kind: "copy", label: spec.fallback, empty: false }
  const text = raw.text?.trim()
  if (text) return { kind: spec.kind, label: text, empty: false }
  return { kind: spec.kind, label: draft ? "Button text" : spec.fallback, empty: draft }
}

/** WhatsApp shows up to three buttons; past that, the first two and "See all options". */
export function visibleButtons(buttons: PreviewButton[]): PreviewButton[] {
  if (buttons.length <= 3) return buttons
  return [...buttons.slice(0, 2), { kind: "list", label: "See all options", empty: false }]
}

function authentication(c: TemplateComponents, values: PreviewValues | undefined) {
  const auth = c.authentication ?? {}
  // Meta writes the text; the code itself is filled at send time, so show a sample one.
  const code = values?.body?.["1"]
  const body = parseInline(
    `*{{1}}* is your verification code.${auth.add_security_recommendation ? " For your security, do not share this code." : ""}`,
    { 1: code && (typeof code === "object" || code.trim()) ? code : "123456" },
  )
  const minutes = auth.code_expiration_minutes
  const label =
    auth.otp_type && auth.otp_type !== "COPY_CODE"
      ? auth.autofill_text?.trim() || "Autofill"
      : auth.button_text?.trim() || "Copy code"
  return {
    body,
    footer: minutes ? `This code expires in ${minutes} minute${minutes === 1 ? "" : "s"}.` : null,
    buttons: [{ kind: "copy" as const, label, empty: false }],
  }
}

const NOTES: Partial<Record<TemplateType, string>> = {
  CATALOG: "Shows your WhatsApp catalog.",
  MPM: "Products are chosen when you send it.",
  SPM: "The product is chosen when you send it.",
}

export function previewModel(
  components: TemplateComponents | null | undefined,
  options: { values?: PreviewValues; draft?: boolean } = {},
): PreviewModel {
  const { values, draft = false } = options
  const c: TemplateComponents = components ?? {}
  const type = (c.type ?? "STANDARD") as TemplateType
  const partial = Array.isArray(c.unsupported) && c.unsupported.length > 0
  const base = { type, offer: null, cards: [], callPermission: false, note: NOTES[type] ?? null, partial }

  if (type === "AUTHENTICATION") {
    const auth = authentication(c, values)
    return { ...base, header: null, body: auth.body, bodyEmpty: false, footer: auth.footer, buttons: auth.buttons }
  }

  const bodyText = c.body?.text ?? ""
  const fixed = FIXED[type]
  const offerText = c.limited_time_offer?.text ?? ""

  return {
    ...base,
    offer:
      type === "LIMITED_TIME_OFFER"
        ? { text: offerText.trim() || "Expiring offer!", empty: !offerText.trim(), expires: c.limited_time_offer?.has_expiration ?? true }
        : null,
    // Catalog and single-product messages lead with a product image Meta picks.
    header: type === "CATALOG" || type === "SPM" ? { kind: "media", format: "PRODUCT" } : header(c.header, values),
    body: parseInline(bodyText, values?.body),
    bodyEmpty: !bodyText.trim(),
    footer: c.footer?.text?.trim() || null,
    buttons: [...(c.buttons ?? []).map((b) => button(b, draft)), ...(fixed ? [{ kind: "catalog" as const, label: fixed, empty: false }] : [])],
    cards:
      type === "CAROUSEL"
        ? (c.carousel ?? []).map((card) => {
            const product = String(card.header?.format ?? "").toUpperCase() === "PRODUCT"
            const text = card.body?.text ?? ""
            return {
              header: header(card.header, undefined),
              body: product || !text.trim() ? null : parseInline(text),
              product,
              buttons: (card.buttons ?? []).map((b) => button(b, draft)),
            }
          })
        : [],
    callPermission: type === "CALL_PERMISSION_REQUEST",
  }
}
