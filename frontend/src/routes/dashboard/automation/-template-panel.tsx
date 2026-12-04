// Settings for template steps: pick an approved template, then fill in what it takes when sent
// (header, variables, link endings, codes, cards, products). The API checks them again in
// node_catalog.py and builds Meta's components in messages.py.
import { LocationPaste } from "@/components/location-paste"
import { TemplatePreview } from "@/components/template-preview"
import type { PreviewValue } from "@/lib/template-preview"

import {
  ICONS,
  SAVE_AS_MAX,
  VARIABLES,
  newId,
  quickReplies,
  type CatalogEntry,
  type CatalogProduct,
  type FlowNode,
  type Media,
  type OfferEnds,
  type ProductSection,
  type Template,
  type TemplateButton,
  type TemplateCard,
  type TemplateProps,
  type TemplateValue,
} from "./-flow"
import { Heading, label } from "./-inspector"
import { CatalogSelect, Items, NextStep, Note, ProductPicker, Reply, Section, Text } from "./-interactive-panel"
import { MediaFields, Segmented, field, hint, required } from "./-message-panel"
import { TEMPLATE_STEPS, findTemplate, fitsFallback, freshProps, templateFormat, unsupportedReason } from "./-template-steps"

type Props = {
  node: FlowNode
  entry: CatalogEntry
  templates: Template[]
  media: Map<string, Media>
  onMedia: (files: Media[]) => void
  problem?: string
  onChange: (properties: Record<string, unknown>) => void
  onDelete: () => void
}

export function TemplatePanel({ node, entry, templates, media, onMedia, problem, onChange, onDelete }: Props) {
  const p = node.properties as TemplateProps
  const set = (patch: Partial<TemplateProps>) => onChange({ ...node.properties, ...patch })
  const t = findTemplate(templates, p)
  const step = TEMPLATE_STEPS[node.type]
  const quick = quickReplies(p)
  const callPermission = node.type === "send_template_call_permission"

  return (
    <>
      <Heading kicker="Template" title={entry.label} icon={ICONS[node.type] ?? ICONS.send_template_message} onDelete={onDelete} />
      <div className="rounded-xl bg-[var(--op-chip)] px-2.5 py-2 text-[11px] leading-[1.45] text-[var(--op-ink-2)]">
        Template. Sends any time, even after the 24-hour window. Meta approved the wording, so only the values below can change.
      </div>
      {problem && <div className="rounded-xl bg-[var(--op-warn-bg)] px-3 py-2 text-xs text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">{problem}</div>}

      <TemplateFields
        id={`template-${node.id}`}
        props={p}
        templates={templates}
        fits={step?.fits ?? (() => true)}
        none={step?.none ?? "templates"}
        waits
        media={media}
        onMedia={onMedia}
        onChange={(next) => onChange(next)}
      />

      {t && node.type === "send_template_otp" && <OtpFields t={t} props={p} set={set} />}

      {t && callPermission && <Note>Turn on WhatsApp calling for this number before using this step. WhatsApp lets the customer allow or decline calls from you.</Note>}

      {t && (callPermission || quick.length > 0) ? (
        <Reply
          type={node.type}
          props={p}
          set={set}
          paths={
            callPermission
              ? "Adds “Allowed”, “Declined”, “Other reply” and “No reply” paths."
              : `Adds a path for each quick reply (${[...new Set(quick.map((b) => b.label))].join(", ")}), plus “Other reply” and “No reply”.`
          }
          saves={callPermission ? "Allowed or Declined." : "the button they tapped."}
        />
      ) : (
        <NextStep props={p} set={set} />
      )}

      <div className={`${hint} px-0.5`}>
        If WhatsApp refuses it, for example a paused template or a blocked number, the step takes its “Not sent” path. With nothing connected there, the flow ends.
      </div>
    </>
  )
}

const COST: Record<string, string> = {
  MARKETING: "Marketing template · billed for each delivered message.",
  UTILITY: "Utility template · free while the customer’s 24-hour window is open, billed outside it.",
  AUTHENTICATION: "Authentication template · billed for each delivered message.",
}
const title = (s: string) => `${s.charAt(0)}${s.slice(1).toLowerCase()}`

/** How a value reads in the preview: variables by their names, like ‹First name›. */
function previewValue(value: string): PreviewValue {
  if (!value.includes("{{")) return value
  return { label: value.replace(/\{\{\s*([a-z_][a-z0-9_.]*)\s*(?:\|[^{}]*)?\}\}/g, (_, v: string) => VARIABLES.find(([x]) => x === v)?.[1] ?? v.replace(/^vars\./, "")) }
}
const byToken = (values: TemplateValue[]) => Object.fromEntries(values.map((v) => [v.token, previewValue(v.value)]))

/** Approved-template picker, its preview and every send-time value it takes. Also a message step's
 *  fallback (waits false: it never branches on the answer). */
export function TemplateFields({ id, props, templates, fits = fitsFallback, none = "templates", waits = false, media, onMedia, onChange }: {
  id: string
  props: TemplateProps
  templates: Template[]
  fits?: (t: Template) => boolean
  none?: string
  waits?: boolean
  media: Map<string, Media>
  onMedia: (files: Media[]) => void
  onChange: (p: TemplateProps) => void
}) {
  const key = (t: { name: string; language: string }) => `${t.name}|${t.language}`
  const selected = findTemplate(templates, props)
  const listed = templates.filter(fits)
  const set = (patch: Partial<TemplateProps>) => onChange({ ...props, ...patch })

  const pick = (value: string) => {
    const t = templates.find((x) => key(x) === value)
    if (!t) return set({ template_name: "", language_code: "" })
    onChange(freshProps(t, props, waits))
  }

  const c = selected?.components ?? {}
  const media_ = props.header_media
  return (
    <>
      <div className="flex flex-col gap-2">
        <label htmlFor={id} className={label}>Template</label>
        <select
          id={id}
          value={selected ? key(selected) : ""}
          onChange={(e) => pick(e.target.value)}
          className="min-h-10 cursor-pointer rounded-xl border-0 bg-[var(--op-field)] px-3 text-sm text-[var(--op-ink)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] outline-none"
        >
          <option value="">{listed.length ? "Choose an approved template…" : `No approved ${none} yet`}</option>
          {listed.map((t) => {
            const reason = unsupportedReason(t)
            return (
              <option key={key(t)} value={key(t)} disabled={!!reason}>
                {t.name} · {t.language}{reason ? ` (can’t send: ${reason})` : ""}
              </option>
            )
          })}
        </select>
        {props.template_name && !selected && (
          <Note warn>“{props.template_name}” ({props.language_code}) is no longer an approved template. Pick another.</Note>
        )}
        {selected ? (
          <span className={hint}>{[title(selected.category), templateFormat(selected), selected.language].join(" · ")}</span>
        ) : (
          <span className={hint}>Only approved templates are listed. Create one under Templates, and it shows here once Meta approves it.</span>
        )}
      </div>

      {selected && (
        <div className="flex flex-col gap-2">
          <span className={label}>Preview</span>
          <TemplatePreview
            components={selected.components}
            values={{
              header: byToken(props.header),
              body: props.template_type === "AUTHENTICATION" ? undefined : byToken(props.body),
              media: media_?.source === "url" && !media_.url.includes("{{") ? { url: media_.url } : media_?.media_id ? { name: media.get(media_.media_id)?.filename } : undefined,
            }}
          />
          {COST[selected.category] && <span className={hint}>{COST[selected.category]}</span>}
        </div>
      )}

      {selected && (props.header.length > 0 || media_ || props.header_location) && (
        <>
          <Section title="Header" />
          {props.header.map((v) => (
            <Text
              key={v.token}
              name={`Header {{${v.token}}}`}
              value={v.value}
              max={60}
              req
              chips
              placeholder={c.header?.example ?? "Text or a variable"}
              onChange={(value) => set({ header: props.header.map((x) => (x.token === v.token ? { ...x, value } : x)) })}
              help="Header text is limited to 60 characters, including this value."
            />
          ))}
          {media_ && (
            <>
              <MediaFields
                key={media_.format}
                kind={media_.format}
                props={media_}
                media={media}
                onMedia={onMedia}
                set={(patch) => set({ header_media: { ...media_, ...patch } })}
                fileOnly
                label={`Header ${media_.format === "document" ? "PDF" : media_.format}`}
              />
              {media_.format === "document" && (
                <Text name="File name" value={media_.filename} max={240} placeholder="Shown to the customer" onChange={(filename) => set({ header_media: { ...media_, filename } })} />
              )}
              <span className={hint}>Send the same kind of file Meta reviewed with the template. A link can end in a variable, e.g. {"{{vars.invoice}}"}.</span>
            </>
          )}
          {props.header_location && <LocationFields value={props.header_location} onChange={(header_location) => set({ header_location })} />}
        </>
      )}

      {selected && props.body.length > 0 && (
        <>
          <Section title="Variables" />
          <Values
            values={props.body}
            examples={c.body?.examples ?? []}
            onChange={(body) => set({ body })}
            help="Every variable needs a value, or the send fails. Add a fallback for empty contact fields: {{contact.first_name|there}}."
          />
        </>
      )}

      {selected && props.offer_ends && <OfferFields props={props} offer={c.limited_time_offer?.text ?? ""} set={set} />}

      {selected && props.buttons.some((b) => b.type !== "quick_reply") && (
        <>
          <Section title="Buttons" />
          <ButtonValues
            buttons={props.buttons}
            stored={c.buttons ?? []}
            offer={props.template_type === "LIMITED_TIME_OFFER"}
            onChange={(buttons) => set({ buttons })}
          />
        </>
      )}

      {selected && props.cards.length > 0 && props.cards[0].format !== "product" && (
        <MediaCards cards={props.cards} stored={c.carousel ?? []} onChange={(cards) => set({ cards })} />
      )}

      {selected && (["CATALOG", "MPM", "SPM"].includes(props.template_type) || props.cards[0]?.format === "product") && (
        <ProductFields props={props} stored={c.carousel ?? []} set={set} />
      )}
    </>
  )
}

function Values({ values, examples, onChange, help, prefix = "", max = 1024 }: {
  values: TemplateValue[]
  examples: string[]
  onChange: (values: TemplateValue[]) => void
  help?: string
  prefix?: string
  max?: number
}) {
  return (
    <>
      {values.map((v, i) => (
        <Text
          key={v.token}
          name={`${prefix}{{${v.token}}}`}
          value={v.value}
          max={max}
          req
          chips
          placeholder={examples[i] ? `e.g. ${examples[i]}` : "Text or a variable"}
          onChange={(value) => onChange(values.map((x) => (x.token === v.token ? { ...x, value } : x)))}
          help={i === values.length - 1 ? help : undefined}
        />
      ))}
    </>
  )
}

function LocationFields({ value, onChange }: { value: NonNullable<TemplateProps["header_location"]>; onChange: (v: NonNullable<TemplateProps["header_location"]>) => void }) {
  const put = (patch: Partial<typeof value>) => onChange({ ...value, ...patch })
  return (
    <>
      <LocationPaste labelClass={label} inputClass={field} onFound={put} />
      <div className="grid grid-cols-2 gap-2">
        <Text name="Latitude" value={value.latitude} max={32} req mono onChange={(latitude) => put({ latitude })} />
        <Text name="Longitude" value={value.longitude} max={32} req mono onChange={(longitude) => put({ longitude })} />
      </div>
      <Text name="Place name" value={value.name} max={1000} placeholder="Optional" onChange={(name) => put({ name })} />
      <Text name="Address" value={value.address} max={1000} placeholder="Optional" onChange={(address) => put({ address })} help="Set the place each time you send. Live location isn’t supported." />
    </>
  )
}

const ENDS: [OfferEnds, string][] = [["12h", "12 hours"], ["24h", "24 hours"], ["48h", "48 hours"], ["date", "Date"]]

/** datetime-local works in the browser's time zone; the step keeps an exact moment (ISO 8601). */
const toLocal = (iso: string) => {
  const d = new Date(iso)
  if (!iso || Number.isNaN(d.getTime())) return ""
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

function OfferFields({ props, offer, set }: { props: TemplateProps; offer: string; set: (p: Partial<TemplateProps>) => void }) {
  return (
    <>
      <Section title="Offer" />
      <div className="flex flex-col gap-1.5">
        <span className={label}>Offer ends</span>
        <Segmented name="Offer ends" value={props.offer_ends} onPick={(offer_ends) => set({ offer_ends })} options={ENDS} />
        <span className={hint}>Counted from when this step sends. WhatsApp shows “{offer || "the offer"}” with a countdown.</span>
      </div>
      {props.offer_ends === "date" && (
        <label className="flex flex-col gap-1.5">
          <span className={label}>Ends on {required}</span>
          <input
            type="datetime-local"
            value={toLocal(props.offer_ends_at)}
            onChange={(e) => set({ offer_ends_at: e.target.value ? new Date(e.target.value).toISOString() : "" })}
            className={field}
          />
        </label>
      )}
    </>
  )
}

/** Link endings and codes. stored: the template's own buttons, to show where a link goes. */
function ButtonValues({ buttons, stored, offer, onChange, prefix = "" }: {
  buttons: TemplateButton[]
  stored: { url?: string }[]
  offer?: boolean
  onChange: (buttons: TemplateButton[]) => void
  prefix?: string
}) {
  const put = (b: TemplateButton, value: string) => onChange(buttons.map((x) => (x.index === b.index ? { ...x, value } : x)))
  return (
    <>
      {buttons.map((b) => {
        if (b.type === "url") {
          const base = (stored[b.index]?.url ?? "").replace(/\{\{[^}]*\}\}\s*$/, "")
          return (
            <Text
              key={b.index}
              name={`${prefix}Link ending · ${b.label}`}
              value={b.value}
              max={2000}
              req
              mono
              chips
              placeholder="e.g. {{vars.order_id}}"
              onChange={(v) => put(b, v)}
              help={base ? `Added to the end of ${base}` : undefined}
            />
          )
        }
        if (b.type === "copy_code") {
          return (
            <Text
              key={b.index}
              name={`${prefix}${offer ? "Offer code" : "Coupon code"}`}
              value={b.value}
              max={200}
              req
              mono
              chips
              placeholder="e.g. WELCOME10"
              onChange={(v) => put(b, v)}
              help="Copied when the customer taps “Copy code”. Up to 15 characters. Use a variable to give each person their own code."
            />
          )
        }
        return null
      })}
    </>
  )
}

type StoredCard = { header?: { format: string } | null; body?: { text: string; examples: string[] } | null; buttons?: { url?: string }[] }

/** Media carousel cards: the template sets how many there are and what each holds. */
function MediaCards({ cards, stored, onChange }: { cards: TemplateCard[]; stored: StoredCard[]; onChange: (cards: TemplateCard[]) => void }) {
  const put = (i: number, patch: Partial<TemplateCard>) => onChange(cards.map((c, j) => (j === i ? { ...c, ...patch } : c)))
  return (
    <>
      <Section title="Cards" />
      <div className="flex items-baseline justify-between">
        <span className={label}>Cards</span>
        <span className="text-[11px] text-[var(--op-muted)]">{cards.length} cards, set by the template</span>
      </div>
      {cards.map((card, i) => (
        <div key={i} className="flex flex-col gap-2 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line)]">
          <span className="text-xs font-semibold text-[var(--op-ink-2)]">Card {i + 1}</span>
          <Text
            name={`Card ${card.format}`}
            value={card.media_url}
            max={2048}
            req
            mono
            chips
            placeholder="https://"
            onChange={(media_url) => put(i, { media_url })}
            help={`A public link to the ${card.format}. It can hold a variable.`}
          />
          <Values values={card.body} examples={stored[i]?.body?.examples ?? []} prefix="Card text " max={160} onChange={(body) => put(i, { body })} />
          <ButtonValues buttons={card.buttons} stored={stored[i]?.buttons ?? []} onChange={(buttons) => put(i, { buttons })} />
        </div>
      ))}
      <span className={hint}>Each card needs its own {cards[0]?.format === "video" ? "video (MP4 up to 16 MB)" : "image (JPEG or PNG up to 5 MB)"}. Card text can be up to 160 characters, including variables.</span>
    </>
  )
}

function ProductFields({ props, stored, set }: { props: TemplateProps; stored: StoredCard[]; set: (p: Partial<TemplateProps>) => void }) {
  const type = props.template_type
  const one = (p: CatalogProduct | null) => (p ? [p] : [])
  const total = props.sections.reduce((a, s) => a + s.products.length, 0)
  const carousel = props.cards[0]?.format === "product"
  return (
    <>
      <Section title="Products" />
      <CatalogSelect
        value={props.catalog_id}
        onChange={(catalog_id) => {
          if (catalog_id === props.catalog_id) return
          set({
            catalog_id,
            product: null,
            thumbnail: null,
            sections: props.sections.map((s) => ({ ...s, products: [] })),
            cards: props.cards.map((c) => ({ ...c, product: null })),
          })
        }}
      />
      {type === "CATALOG" && (
        <ProductPicker name="Cover product (optional)" catalogId={props.catalog_id} max={1} picked={one(props.thumbnail)} onChange={(ps) => set({ thumbnail: ps[0] ?? null })} />
      )}
      {type === "SPM" && (
        <ProductPicker name="Product" catalogId={props.catalog_id} max={1} picked={one(props.product)} onChange={(ps) => set({ product: ps[0] ?? null })} />
      )}
      {type === "MPM" && (
        <>
          <ProductPicker name="Cover product (optional)" catalogId={props.catalog_id} max={1} picked={one(props.thumbnail)} onChange={(ps) => set({ thumbnail: ps[0] ?? null })} />
          <Items<ProductSection>
            name="Sections"
            items={props.sections}
            min={1}
            max={10}
            counter={`${total} of 30 products`}
            addLabel="+ Add section"
            blank={() => ({ key: newId("s"), title: "", products: [] })}
            onChange={(sections) => set({ sections })}
            help="Up to 10 sections and 30 products. Without a cover, the first product is the thumbnail."
            render={(s, update) => (
              <>
                <Text name="Section title" value={s.title} max={24} req onChange={(t) => update({ title: t })} />
                <ProductPicker name="Products" catalogId={props.catalog_id} max={30 - total + s.products.length} picked={s.products} onChange={(products) => update({ products })} />
              </>
            )}
          />
        </>
      )}
      {carousel && (
        <ProductPicker
          name={`Products · ${props.cards.filter((c) => c.product).length} of ${props.cards.length} cards`}
          catalogId={props.catalog_id}
          max={props.cards.length}
          picked={props.cards.flatMap((c) => one(c.product))}
          onChange={(ps) => set({ cards: props.cards.map((c, i) => ({ ...c, product: ps[i] ?? null })) })}
        />
      )}
      {carousel &&
        props.cards.map((card, i) =>
          card.buttons.some((b) => b.type !== "quick_reply") ? (
            <div key={i} className="flex flex-col gap-2 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line)]">
              <span className="text-xs font-semibold text-[var(--op-ink-2)]">Card {i + 1}{card.product ? ` · ${card.product.name || card.product.retailer_id}` : ""}</span>
              <ButtonValues
                buttons={card.buttons}
                stored={stored[i]?.buttons ?? []}
                onChange={(buttons) => set({ cards: props.cards.map((c, j) => (j === i ? { ...c, buttons } : c)) })}
              />
            </div>
          ) : null,
        )}
      <Note>
        {type === "CATALOG"
          ? "Opens your catalog in the chat. Without a cover product it shows the catalog’s first item."
          : carousel
            ? `One product per card, in the order you pick them. The template has ${props.cards.length} cards.`
            : "Customers can view products, add them to a cart and order inside WhatsApp."}
      </Note>
    </>
  )
}

const LENGTHS: ["4" | "6" | "8", string][] = [["4", "4 digits"], ["6", "6 digits"], ["8", "8 digits"]]

function OtpFields({ t, props, set }: { t: Template; props: TemplateProps; set: (p: Partial<TemplateProps>) => void }) {
  const auth = t.components?.authentication
  const generate = props.code_source !== "variable"
  return (
    <>
      <Section title="Code" />
      <div className="flex flex-col gap-1.5">
        <span className={label}>Code</span>
        <Segmented
          name="Code"
          value={generate ? "generate" : "variable"}
          onPick={(code_source) => set({ code_source, save_as: code_source === "generate" ? props.save_as || "otp" : props.save_as })}
          options={[["generate", "Generate"], ["variable", "From a variable"]]}
        />
      </div>
      {generate ? (
        <>
          <div className="flex flex-col gap-1.5">
            <span className={label}>Length</span>
            <Segmented name="Length" value={props.code_length ?? "6"} onPick={(code_length) => set({ code_length })} options={LENGTHS} />
          </div>
          <label className="flex flex-col gap-1.5">
            <span className={label}>Save the code as</span>
            <input
              type="text"
              value={props.save_as}
              maxLength={SAVE_AS_MAX}
              onChange={(e) => set({ save_as: e.target.value.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^[^a-z]+/, "") })}
              className={`${field} font-mono text-xs`}
            />
            <span className={hint}>A new code each run, kept as {`{{vars.${props.save_as || "otp"}}}`} so a later step can use it.</span>
          </label>
        </>
      ) : (
        <Text name="Variable" value={props.code ?? ""} max={200} req mono chips placeholder="{{vars.code}}" onChange={(code) => set({ code })} help="The code can be up to 15 characters." />
      )}
      <Note>
        {auth?.otp_type && auth.otp_type !== "COPY_CODE"
          ? "One-tap autofill opens your Android app with the code filled in. Where that isn’t possible, WhatsApp shows a Copy code button instead."
          : "Customers tap Copy code and paste it into your app or website."}
      </Note>
      <Note>
        Meta writes the message text.{auth?.code_expiration_minutes ? ` The security tip and the ${auth.code_expiration_minutes}-minute expiry were chosen when the template was created.` : " Its wording was chosen when the template was created."}
      </Note>
    </>
  )
}
