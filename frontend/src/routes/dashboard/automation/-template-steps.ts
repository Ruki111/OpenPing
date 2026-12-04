// Template steps: which approved templates each one sends, and the values a template takes when
// it's picked. Meta fixed the wording at approval, so a step only fills in send-time values; the API
// turns them into the Cloud API's components (flow_workflow/messages.py template_message).
import type { TemplateButton as StoredButton } from "@/stores/template-builder"

import { variableTokens, type Template, type TemplateButton, type TemplateCard, type TemplateProps, type TemplateType } from "./-flow"

const typeOf = (t: Template): TemplateType => (t.components?.type ?? "STANDARD") as TemplateType
const hasCopyCode = (t: Template) => (t.components?.buttons ?? []).some((b) => b.type === "COPY_CODE")
const productCards = (t: Template) => (t.components?.carousel ?? []).some((c) => String(c.header?.format ?? "").toUpperCase() === "PRODUCT")

/** Per step type: the templates it lists, and what the steps library says about it. */
export const TEMPLATE_STEPS: Record<string, { fits: (t: Template) => boolean; hint: string; none: string }> = {
  send_template_message: {
    fits: (t) => typeOf(t) === "STANDARD" && !hasCopyCode(t),
    hint: "Text, image, video, PDF or location header, body, footer and up to 10 buttons",
    none: "standard templates",
  },
  send_template_carousel: {
    fits: (t) => typeOf(t) === "CAROUSEL" && !productCards(t),
    hint: "2 to 10 swipeable image or video cards",
    none: "media card carousel templates",
  },
  send_template_offer: {
    fits: (t) => typeOf(t) === "LIMITED_TIME_OFFER",
    hint: "An offer with a countdown, a code and a link",
    none: "limited-time offer templates",
  },
  send_template_coupon: {
    fits: (t) => typeOf(t) === "STANDARD" && hasCopyCode(t),
    hint: "A code the customer copies with one tap",
    none: "templates with a copy-code button",
  },
  send_template_products: {
    fits: (t) => ["CATALOG", "MPM", "SPM"].includes(typeOf(t)) || (typeOf(t) === "CAROUSEL" && productCards(t)),
    hint: "Catalog, multi-product, single product or product carousel",
    none: "catalog or product templates",
  },
  send_template_call_permission: {
    fits: (t) => typeOf(t) === "CALL_PERMISSION_REQUEST",
    hint: "Ask if your team can call them on WhatsApp",
    none: "call permission request templates",
  },
  send_template_otp: {
    fits: (t) => typeOf(t) === "AUTHENTICATION",
    hint: "A login or verification code",
    none: "authentication templates",
  },
}

/** A message step's fallback can't wait for an answer or send a code: everything else. */
export const fitsFallback = (t: Template) => !["CALL_PERMISSION_REQUEST", "AUTHENTICATION"].includes(typeOf(t))

/** Why a template can't be sent from a flow, or null. */
export function unsupportedReason(t: Template): string | null {
  if (t.components?.unsupported?.length) return "it has parts OpenPing can’t send yet"
  return null
}

export function findTemplate(templates: Template[], p: Pick<TemplateProps, "template_name" | "language_code">) {
  return templates.find((t) => t.name === p.template_name && t.language === p.language_code)
}

/** The format a picked template is, as the builder names it. */
export function templateFormat(t: Template): string {
  const type = typeOf(t)
  if (type === "CAROUSEL") return productCards(t) ? "Product carousel" : "Media carousel"
  if (type === "STANDARD") return hasCopyCode(t) ? "Coupon code" : "Standard"
  return {
    AUTHENTICATION: "One-time password",
    LIMITED_TIME_OFFER: "Limited-time offer",
    CATALOG: "Catalog",
    MPM: "Multi-product",
    SPM: "Single product",
    CALL_PERMISSION_REQUEST: "Call permission",
  }[type]
}

const values = (text?: string | null) => variableTokens(text).map((token) => ({ token, value: "" }))

/** The buttons that take a value when sent, keeping their place among all the template's buttons. */
function buttonSlots(buttons: StoredButton[] | undefined): TemplateButton[] {
  return (buttons ?? []).flatMap((b, index): TemplateButton[] => {
    if (b.type === "QUICK_REPLY") return [{ index, type: "quick_reply", label: b.text, value: "" }]
    if (b.type === "URL" && variableTokens(b.url).length) return [{ index, type: "url", label: b.text, value: "" }]
    if (b.type === "COPY_CODE") return [{ index, type: "copy_code", label: "Copy code", value: "" }]
    return []
  })
}

/** A step's values for a freshly picked template. waits: start with its answers branching (a step,
 *  not a fallback). The catalog carries over, so switching templates keeps it. */
export function freshProps(t: Template, prev: TemplateProps, waits: boolean): TemplateProps {
  const c = t.components ?? {}
  const type = typeOf(t)
  const format = String(c.header?.format ?? "").toUpperCase()
  const media = format === "IMAGE" || format === "VIDEO" || format === "DOCUMENT"
  const cards: TemplateCard[] = (c.carousel ?? []).map((card) => ({
    format: String(card.header?.format ?? "IMAGE").toLowerCase() as TemplateCard["format"],
    media_url: "",
    product: null,
    body: values(card.body?.text),
    buttons: buttonSlots(card.buttons),
  }))
  const next: TemplateProps = {
    ...prev,
    template_name: t.name,
    language_code: t.language,
    template_type: type,
    header: format === "TEXT" ? values(c.header?.text) : [],
    header_media: media ? { format: format.toLowerCase() as "image" | "video" | "document", source: "file", media_id: null, url: "", filename: "" } : null,
    header_location: format === "LOCATION" ? { latitude: "", longitude: "", name: "", address: "" } : null,
    body: type === "AUTHENTICATION" ? [] : values(c.body?.text),
    buttons: buttonSlots(c.buttons),
    cards,
    product: null,
    thumbnail: null,
    sections: type === "MPM" ? [{ key: "s1", title: "", products: [] }] : [],
    offer_ends: type === "LIMITED_TIME_OFFER" && c.limited_time_offer?.has_expiration !== false ? "24h" : "",
    offer_ends_at: "",
    save_as: "",
  }
  next.wait_for_reply = waits && (type === "CALL_PERMISSION_REQUEST" || [...next.buttons, ...(cards[0]?.buttons ?? [])].some((b) => b.type === "quick_reply"))
  // One way on: a step that now waits for a reply has no pause.
  next.pause = next.wait_for_reply ? null : (prev.pause ?? null)
  if (type === "AUTHENTICATION") next.save_as = prev.save_as || "otp"
  return next
}

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`
const HEADERS: Record<string, string> = { TEXT: "Text header", IMAGE: "Image header", VIDEO: "Video header", DOCUMENT: "PDF header", LOCATION: "Location header" }
const ENDS: Record<string, string> = { "12h": "in 12 hours", "24h": "in 24 hours", "48h": "in 48 hours" }

/** One line about what the step sends, for its card on the canvas. */
export function templateSummary(t: Template, p: TemplateProps): string {
  const c = t.components ?? {}
  const vars = p.header.length + p.body.length
  const varText = vars ? plural(vars, "variable") : "No variables"
  switch (templateFormat(t)) {
    case "Standard":
      return [HEADERS[String(c.header?.format ?? "").toUpperCase()] ?? "No header", varText, plural((c.buttons ?? []).length, "button")].join(" · ")
    case "Coupon code":
      return [`Code ${p.buttons.find((b) => b.type === "copy_code")?.value || "missing"}`, varText.toLowerCase()].join(" · ")
    case "Media carousel":
      return `${plural(p.cards.length, "card")} · ${(c.carousel?.[0]?.buttons ?? []).map((b) => b.text).join(" + ") || "no buttons"}`
    case "Limited-time offer": {
      const ends = p.offer_ends === "date" ? (p.offer_ends_at ? new Date(p.offer_ends_at).toLocaleString() : "on a set date") : ENDS[p.offer_ends]
      const code = p.buttons.find((b) => b.type === "copy_code")
      return [ends ? `Ends ${ends}` : "No countdown", code && `code ${code.value || "missing"}`].filter(Boolean).join(" · ")
    }
    case "Call permission":
      return "Asks to call them on WhatsApp"
    case "One-time password": {
      const a = c.authentication
      const how = a?.otp_type && a.otp_type !== "COPY_CODE" ? "One-tap autofill" : "Copy code"
      return [how, a?.code_expiration_minutes && `expires in ${a.code_expiration_minutes} min`].filter(Boolean).join(" · ")
    }
    case "Catalog":
      return `Cover: ${p.thumbnail?.name || "first catalog item"}`
    case "Multi-product":
      return `${plural(p.sections.reduce((a, s) => a + s.products.length, 0), "product")} in ${plural(p.sections.length, "section")}`
    case "Single product":
      return p.product?.name || "Choose a product"
    case "Product carousel":
      return `${plural(p.cards.filter((x) => x.product).length, "product card")} of ${p.cards.length}`
    default:
      return varText
  }
}
