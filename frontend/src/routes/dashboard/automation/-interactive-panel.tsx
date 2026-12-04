// Settings for interactive steps. Fields and limits are the WhatsApp Cloud API's for each type
// (the API checks them again in node_catalog.py). Steps that wait for a reply get a port per
// expected answer, plus "Other reply" and "No reply".
import { useContext, useEffect, useRef, useState } from "react"

import { Dropdown } from "@/components/ui/dropdown"
import {
  PAUSE_MAX_MINUTES,
  SAVE_AS_MAX,
  TEXT_MAX,
  api,
  newId,
  pauseMinutes,
  type Pause,
  type PauseUnit,
  type AddressRequestProps,
  type ButtonsProps,
  type CarouselCard,
  type CatalogProduct,
  type CatalogProps,
  type CtaUrlProps,
  type FlowNode,
  type FlowProps,
  type HeaderType,
  type InteractiveHeader,
  type ListProps,
  type ListRow,
  type LocationRequestProps,
  type Media,
  type MediaCarouselProps,
  type MetaCatalog,
  type MetaProduct,
  type ProductCarouselProps,
  type ProductListProps,
  type ProductProps,
  type QuestionProps,
  type ReplyButton,
  type WaitingProps,
  type WaitTimeout,
  type WhatsAppFlow,
} from "./-flow"
import { label } from "./-inspector"
import { MediaFields, RadioCard, Segmented, ToggleRow, field, hint, optional, required } from "./-message-panel"
import { VariablePicker, Variables, insertAtCursor, suggestAnswerName, touch } from "./-variables"

type Set = (patch: Record<string, unknown>) => void
type Props = { node: FlowNode; media: Map<string, Media>; onMedia: (files: Media[]) => void; set: Set }

export function InteractiveFields({ node, media, onMedia, set }: Props) {
  const p = node.properties
  switch (node.type) {
    case "send_question":
      return <QuestionFields props={p as QuestionProps} set={set} />
    case "send_buttons":
      return <ButtonsFields props={p as ButtonsProps} media={media} onMedia={onMedia} set={set} />
    case "send_list":
      return <ListFields props={p as ListProps} set={set} />
    case "send_cta_url":
      return <CtaFields props={p as CtaUrlProps} media={media} onMedia={onMedia} set={set} />
    case "send_location_request":
      return <LocationRequestFields props={p as LocationRequestProps} set={set} />
    case "send_flow":
      return <FlowFields props={p as FlowProps} set={set} />
    case "send_media_carousel":
      return <CarouselFields props={p as MediaCarouselProps} set={set} />
    case "send_product":
      return <ProductFields props={p as ProductProps} set={set} />
    case "send_product_list":
      return <ProductListFields props={p as ProductListProps} set={set} />
    case "send_catalog":
      return <CatalogFields props={p as CatalogProps} set={set} />
    case "send_product_carousel":
      return <ProductCarouselFields props={p as ProductCarouselProps} set={set} />
    case "send_address_request":
      return <AddressFields props={p as AddressRequestProps} set={set} />
    default:
      return null
  }
}

// ---- Building blocks ----

const count = (v: string, max: number) => `${v.length.toLocaleString("en-US")} / ${max.toLocaleString("en-US")}`

export function Text({ name, value, max, onChange, req, help, placeholder, mono, area, rows = 4, chips }: {
  name: string
  value: string
  max: number
  onChange: (v: string) => void
  req?: boolean
  help?: string
  placeholder?: string
  mono?: boolean
  area?: boolean
  rows?: number
  chips?: boolean
}) {
  const ref = useRef<HTMLInputElement & HTMLTextAreaElement>(null)
  const props = {
    ref,
    value,
    onFocus: touch,
    maxLength: max,
    placeholder,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => onChange(e.target.value),
  }
  return (
    <label className="flex flex-col gap-1.5">
      <span className="flex items-baseline justify-between gap-2">
        <span className={label}>{name} {req ? required : !placeholder ? optional : null}</span>
        {max <= 4096 && <span className="text-[11px] text-[var(--op-muted)] tabular-nums">{count(value, max)}</span>}
      </span>
      {area ? (
        <textarea {...props} rows={rows} className={`${field} resize-y py-2.5 leading-normal`} />
      ) : (
        <input {...props} type="text" className={`${field} ${mono ? "font-mono text-xs" : ""}`} />
      )}
      {chips && (
        <VariablePicker
          value={value}
          onInsert={(v) => {
            const next = insertAtCursor(ref.current, value, v, max)
            if (next !== null) onChange(next)
          }}
        />
      )}
      {help && <span className={hint}>{help}</span>}
    </label>
  )
}

export function Section({ title }: { title: string }) {
  return <div className="border-t border-[var(--op-line-2)] pt-3.5 text-[15px] font-semibold tracking-[-0.01em] text-[var(--op-ink)]">{title}</div>
}

export function Note({ children, warn }: { children: React.ReactNode; warn?: boolean }) {
  return (
    <div className={`rounded-xl px-[11px] py-[9px] text-xs leading-[1.45] ${warn ? "bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]" : "bg-[var(--op-chip)] text-[var(--op-ink-2)]"}`}>
      {children}
    </div>
  )
}

/** A list of editable items (buttons, rows, cards, sections). */
export function Items<T extends { key: string }>({ name, items, max, min, onChange, blank, render, counter, help, addLabel }: {
  name: string
  items: T[]
  max: number
  min: number
  onChange: (items: T[]) => void
  blank: () => T
  render: (item: T, update: (patch: Partial<T>) => void, i: number) => React.ReactNode
  counter: string
  help?: string
  addLabel: string
}) {
  const one = name.replace(/s$/, "")
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between">
        <span className={label}>{name}</span>
        <span className="text-[11px] text-[var(--op-muted)] tabular-nums">{counter}</span>
      </div>
      {items.map((item, i) => (
        <div key={item.key} className="flex flex-col gap-2 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line)]">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[var(--op-ink-2)]">{one} {i + 1}</span>
            {items.length > min && (
              <button type="button" onClick={() => onChange(items.filter((x) => x.key !== item.key))} className="cursor-pointer border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--op-bad)]">
                Remove
              </button>
            )}
          </div>
          {render(item, (patch) => onChange(items.map((x) => (x.key === item.key ? { ...x, ...patch } : x))), i)}
        </div>
      ))}
      {items.length < max && (
        <button type="button" onClick={() => onChange([...items, blank()])} className="min-h-9 cursor-pointer rounded-full border border-dashed border-[#E2C3AE] bg-[var(--op-peach-4)] text-xs font-semibold text-[var(--op-rust)]">
          {addLabel}
        </button>
      )}
      {help && <span className={hint}>{help}</span>}
    </div>
  )
}

/** A reply ID from a title: what the flow receives when someone taps. */
const slug = (s: string) => s.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 60)

const TIMEOUTS: [WaitTimeout, string][] = [["30m", "30 min"], ["1h", "1 hour"], ["4h", "4 hours"], ["23h", "23 hours"]]

/** An answer's name: lower-case letters, digits and _, starting with a letter (SAVE_AS in the API). */
const answerName = (s: string) => s.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^[^a-z]+/, "").slice(0, SAVE_AS_MAX)

const PAUSE_UNITS: [PauseUnit, string][] = [["minutes", "Minutes"], ["hours", "Hours"], ["days", "Days"]]

/** When the run goes on to the next step. One choice per step: right away, after a pause, or (steps
 *  the contact can answer; paths says what that adds) when they reply. The API keeps it to one too
 *  (node_catalog.py NextStep). trigger: the keyword trigger, which sends nothing itself. */
export function NextStep({ props, set, paths, trigger }: {
  props: { wait_for_reply?: boolean; pause?: Pause | null }
  set: Set
  paths?: string
  trigger?: boolean
}) {
  const mode = paths && props.wait_for_reply ? "reply" : props.pause ? "pause" : "now"
  // Steps without a reply setting don't get one.
  const noReply = "wait_for_reply" in props ? { wait_for_reply: false } : {}
  const pause = props.pause
  const minutes = pause ? pauseMinutes(pause) : 0
  return (
    <>
      <Section title="Next step" />
      <div role="radiogroup" aria-label="Next step" className="flex flex-col gap-2">
        <RadioCard
          on={mode === "now"}
          label="Right away"
          hint={trigger ? "Starts the first step as soon as a message matches." : "Goes on as soon as this message is sent."}
          onPick={() => set({ ...noReply, pause: null })}
        />
        <RadioCard
          on={mode === "pause"}
          label="After a pause"
          hint={`${trigger ? "Waits, then starts the first step." : "Sends this message, waits, then goes on."} Messages they send in the meantime go to the inbox.`}
          onPick={() => set({ ...noReply, pause: pause ?? { amount: 1, unit: "hours" } })}
        />
        {paths && (
          <RadioCard
            on={mode === "reply"}
            label="When they reply"
            hint={`Waits for their answer. ${paths}`}
            onPick={() => set({ wait_for_reply: true, pause: null })}
          />
        )}
      </div>
      {mode === "pause" && pause && (
        <div className="flex flex-col gap-1.5">
          <span className={label}>Pause for</span>
          <div className="flex gap-2">
            <input
              type="number"
              inputMode="numeric"
              aria-label="Pause length"
              min={1}
              value={pause.amount || ""}
              onChange={(e) => set({ pause: { ...pause, amount: Math.max(0, Math.min(PAUSE_MAX_MINUTES, Math.floor(Number(e.target.value) || 0))) } })}
              className={`${field} w-20 flex-none`}
            />
            <div className="min-w-0 flex-1">
              <Segmented name="Pause unit" value={pause.unit} onPick={(unit) => set({ pause: { ...pause, unit } })} options={PAUSE_UNITS} />
            </div>
          </div>
          <span className={hint}>
            {minutes < 1 || minutes > PAUSE_MAX_MINUTES ? "Choose 1 minute to 30 days. " : ""}
            {trigger ? "" : "If this message isn’t sent, the flow takes “Not sent” at once. "}A long pause can close the 24-hour window: session steps after it then follow their “If the 24-hour window has closed” setting.
          </span>
        </div>
      )}
    </>
  )
}

/** type: the step's, to suggest an answer name. always: the step can't be sent without waiting (a
 *  question). saves: what {{vars.<name>}} holds. Also says when the run goes on (NextStep). */
export function Reply({ type, props, set, paths, saves, always, children }: {
  type: string
  props: Pick<WaitingProps, "wait_for_reply" | "reply_timeout" | "save_as"> & { pause?: Pause | null }
  set: Set
  paths?: string
  saves: string
  always?: boolean
  children?: React.ReactNode
}) {
  const { saved } = useContext(Variables)
  return (
    <>
      {always ? (
        <>
          <Section title="Next step" />
          <span className={hint}>A question always waits for their answer, then takes “Answered” or “No reply”.</span>
        </>
      ) : (
        <NextStep props={props} set={set} paths={paths ?? "Adds a path for each answer, plus “Other reply” and “No reply”."} />
      )}
      {props.wait_for_reply && (
        <>
          <div className="flex flex-col gap-1.5">
            <span className={label}>No reply after</span>
            <Segmented name="No reply after" value={props.reply_timeout} onPick={(v) => set({ reply_timeout: v })} options={TIMEOUTS} />
            <span className={hint}>
              Their next message is the answer, even if it matches another flow’s keyword. At most 23 hours: after that only a template could reach them.
            </span>
          </div>
          <div className="flex flex-col rounded-[14px] shadow-[inset_0_0_0_1px_var(--op-line)] [&>button:first-child]:border-t-0">
            <ToggleRow
              on={!!props.save_as}
              label="Save the answer"
              hint={`Later steps can put it in their messages from “Insert variable”: ${saves}`}
              onFlip={(on) => set({ save_as: on ? suggestAnswerName(type, saved) : "" })}
            />
          </div>
          {props.save_as && (
            <label className="flex flex-col gap-1.5">
              <span className={label}>Answer name</span>
              <input
                type="text"
                value={props.save_as}
                maxLength={SAVE_AS_MAX}
                onChange={(e) => set({ save_as: answerName(e.target.value) || props.save_as })}
                className={`${field} font-mono text-xs`}
              />
              <span className={hint}>
                How “Insert variable” lists it. It lasts for the rest of this run; with no reply it stays empty. Steps saving the same name keep the latest reply.
              </span>
            </label>
          )}
          {props.save_as && children}
        </>
      )}
    </>
  )
}

const HEADER_NAMES: Record<HeaderType, string> = { none: "None", text: "Text", image: "Image", video: "Video", document: "Document" }

function Header({ header, set, media, onMedia, linkOnly }: {
  header: InteractiveHeader
  set: (h: InteractiveHeader) => void
  media: Map<string, Media>
  onMedia: (files: Media[]) => void
  linkOnly?: boolean
}) {
  const put = (patch: Partial<InteractiveHeader>) => set({ ...header, ...patch })
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <span className={label}>Header</span>
        <Segmented
          name="Header"
          value={header.type}
          onPick={(type) => put({ type, ...(linkOnly ? { source: "url" as const } : {}) })}
          options={(Object.keys(HEADER_NAMES) as HeaderType[]).map((t) => [t, HEADER_NAMES[t]])}
        />
      </div>
      {header.type === "text" && <Text name="Header text" value={header.text} max={60} onChange={(text) => put({ text })} req chips />}
      {header.type !== "none" && header.type !== "text" && (
        <MediaFields
          key={header.type}
          kind={header.type}
          props={header}
          media={media}
          onMedia={onMedia}
          set={(patch) => put(patch as Partial<InteractiveHeader>)}
          fileOnly
          linkOnly={linkOnly}
          label={`Header ${header.type}`}
        />
      )}
    </>
  )
}

function BodyFooter({ props, set, max = 1024, bodyRequired = true }: { props: { body: string; footer?: string }; set: Set; max?: number; bodyRequired?: boolean }) {
  return (
    <>
      <Text name="Message" value={props.body} max={max} onChange={(body) => set({ body })} req={bodyRequired} area chips />
      {props.footer !== undefined && <Text name="Footer" value={props.footer} max={60} onChange={(footer) => set({ footer })} placeholder="Optional" chips />}
    </>
  )
}

// ---- Steps ----

function ButtonsFields({ props, media, onMedia, set }: { props: ButtonsProps; media: Map<string, Media>; onMedia: (f: Media[]) => void; set: Set }) {
  return (
    <>
      <Header header={props.header} set={(header) => set({ header })} media={media} onMedia={onMedia} />
      <BodyFooter props={props} set={set} />
      <Section title="Buttons" />
      <Items<ReplyButton>
        name="Buttons"
        items={props.buttons}
        min={1}
        max={3}
        counter={`${props.buttons.length} of 3`}
        addLabel="+ Add button"
        blank={() => ({ key: newId("b"), title: "", id: "" })}
        onChange={(buttons) => set({ buttons })}
        help="Titles must be different. The reply ID is what WhatsApp sends back when someone taps; it picks the button’s path."
        render={(b, update) => (
          <>
            <Text
              name="Title"
              value={b.title}
              max={20}
              req
              // The ID follows the title until it's edited by hand.
              onChange={(title) => update({ title, ...(b.id === slug(b.title) ? { id: slug(title) } : {}) })}
            />
            <Text name="Reply ID" value={b.id} max={256} req mono onChange={(id) => update({ id })} />
          </>
        )}
      />
      <Reply
        type="send_buttons"
        props={props}
        set={set}
        paths="Adds a path for each button, plus “Other reply” and “No reply”."
        saves="the button they tapped (or what they typed instead) and its reply ID."
      />
    </>
  )
}

function ListFields({ props, set }: { props: ListProps; set: Set }) {
  const sections = new Set(props.rows.map((r) => r.section.trim()))
  return (
    <>
      <Text name="Header" value={props.header_text} max={60} onChange={(header_text) => set({ header_text })} placeholder="Optional" chips />
      <BodyFooter props={props} set={set} max={4096} />
      <Text name="Menu button" value={props.button} max={20} onChange={(button) => set({ button })} req help="Customers tap this to open the list." />
      <Section title="Rows" />
      <Items<ListRow>
        name="Rows"
        items={props.rows}
        min={1}
        max={10}
        counter={`${props.rows.length} of 10 rows · ${sections.size} ${sections.size === 1 ? "section" : "sections"}`}
        addLabel="+ Add row"
        blank={() => ({ key: newId("r"), section: props.rows.at(-1)?.section ?? "", title: "", description: "", id: "" })}
        onChange={(rows) => set({ rows })}
        help="Rows with the same section name are grouped under it. Up to 10 rows across all sections; with one section the name is optional."
        render={(r, update) => (
          <>
            <Text name="Section" value={r.section} max={24} onChange={(section) => update({ section })} placeholder="e.g. Orders" />
            <Text name="Title" value={r.title} max={24} req onChange={(title) => update({ title, ...(r.id === slug(r.title) ? { id: slug(title) } : {}) })} />
            <Text name="Description" value={r.description} max={72} onChange={(description) => update({ description })} placeholder="Optional" />
            <Text name="Row ID" value={r.id} max={200} req mono onChange={(id) => update({ id })} />
          </>
        )}
      />
      <Reply
        type="send_list"
        props={props}
        set={set}
        paths="Adds a path for each row, plus “Other reply” and “No reply”."
        saves="the row they picked (or what they typed instead), its row ID and description."
      />
    </>
  )
}

function CtaFields({ props, media, onMedia, set }: { props: CtaUrlProps; media: Map<string, Media>; onMedia: (f: Media[]) => void; set: Set }) {
  return (
    <>
      <Header header={props.header} set={(header) => set({ header })} media={media} onMedia={onMedia} linkOnly />
      <BodyFooter props={props} set={set} />
      <Section title="Button" />
      <Text name="Button label" value={props.label} max={20} req onChange={(label) => set({ label })} />
      <Text
        name="Link"
        value={props.url}
        max={2000}
        req
        mono
        onChange={(url) => set({ url })}
        chips
        help="Opens in the customer’s browser. Variables work in the link and are URL-encoded. Tapping it doesn’t notify the flow."
      />
    </>
  )
}

function LocationRequestFields({ props, set }: { props: LocationRequestProps; set: Set }) {
  return (
    <>
      <BodyFooter props={props} set={set} />
      <Note>WhatsApp adds a fixed “Send location” button. Customers may include a place name and address with the pin.</Note>
      <Reply
        type="send_location_request"
        props={props}
        set={set}
        paths="Adds “Shared”, “Other reply” and “No reply” paths."
        saves="the place, its coordinates, name and address."
      />
    </>
  )
}

function QuestionFields({ props, set }: { props: QuestionProps; set: Set }) {
  return (
    <>
      <Text name="Question" value={props.text} max={TEXT_MAX} onChange={(text) => set({ text })} req area chips placeholder="What’s your name?" />
      <Note>Whatever they send next is the answer: text, or a photo, video or document with its caption.</Note>
      <Reply type="send_question" props={props} set={set} saves="what they wrote, or their file’s caption." always />
    </>
  )
}

/** Names of the fields a Flow sends back, so later steps can pick them; OpenPing can't read them from the Flow. */
function ReplyFields({ fields, onChange }: { fields: string[]; onChange: (fields: string[]) => void }) {
  const [draft, setDraft] = useState("")
  const add = () => {
    const name = draft.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_|_$/g, "")
    if (name && !fields.includes(name) && fields.length < 30) onChange([...fields, name])
    setDraft("")
  }
  return (
    <div className="flex flex-col gap-1.5">
      <span className={label}>Fields it sends back {optional}</span>
      {fields.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {fields.map((f) => (
            <span key={f} className="flex items-center gap-1 rounded-full bg-[var(--op-chip)] py-1 pr-1 pl-2.5 font-mono text-[11px] text-[var(--op-ink-2)]">
              {f}
              <button type="button" aria-label={`Remove ${f}`} onClick={() => onChange(fields.filter((x) => x !== f))} className="cursor-pointer border-0 bg-transparent px-1 text-[var(--op-muted-2)]">×</button>
            </span>
          ))}
        </div>
      )}
      <div className="flex gap-1.5">
        <input
          type="text"
          value={draft}
          placeholder="e.g. email"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault()
              add()
            }
          }}
          className={`${field} flex-1 font-mono text-xs`}
        />
        <button type="button" onClick={add} className="min-h-10 cursor-pointer rounded-xl border-0 bg-[var(--op-peach)] px-3 text-[12px] font-semibold text-[var(--op-rust-2)]">Add</button>
      </div>
      <span className={hint}>The names in the payload of the Flow’s last screen. Listed fields show up in “Insert variable”; every field is saved either way.</span>
    </div>
  )
}

// ---- WhatsApp Flows and catalogs, listed live from Meta ----

function useMeta<T>(path: string | null): { data: T | null; error: string } {
  // Results are kept with the path they answer, so a new path reads as loading until it lands.
  const [state, setState] = useState<{ path: string; data: T | null; error: string } | null>(null)
  useEffect(() => {
    if (!path) return
    let cancelled = false
    api<T>(path)
      .then((data) => !cancelled && setState({ path, data, error: "" }))
      .catch((e) => !cancelled && setState({ path, data: null, error: e instanceof Error ? e.message : "Could not load from WhatsApp" }))
    return () => {
      cancelled = true
    }
  }, [path])
  return state && state.path === path ? state : { data: null, error: "" }
}

function FlowFields({ props, set }: { props: FlowProps; set: Set }) {
  const { data: flows, error } = useMeta<WhatsAppFlow[]>("/flows/meta/whatsapp-flows")
  const chosen = flows?.find((f) => f.id === props.flow_id)
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <span className={label}>WhatsApp Flow {required}</span>
        <Dropdown
          look="filled"
          size="lg"
          aria-label="WhatsApp Flow"
          value={props.flow_id}
          onChange={(id) => {
            const f = flows?.find((x) => x.id === id)
            set({ flow_id: f?.id ?? "", flow_name: f?.name ?? "" })
          }}
          placeholder={flows === null && !error ? "Loading your Flows…" : flows?.length ? "Choose a Flow…" : "No Flows yet"}
          empty={flows === null && !error ? "Loading your Flows…" : "No Flows yet"}
          options={[
            ...(flows ?? []).map((f) => ({ value: f.id, label: f.name, hint: f.status.charAt(0) + f.status.slice(1).toLowerCase().replace(/_/g, " ") })),
            ...(props.flow_id && !chosen && flows ? [{ value: props.flow_id, label: props.flow_name || props.flow_id, hint: "Not found in your WhatsApp account" }] : []),
          ]}
        />
        {error && <span className="text-[11px] text-[var(--op-warn)]">{error}</span>}
        {flows?.length === 0 && <span className={hint}>Create a Flow in WhatsApp Manager → Account tools → Flows, then pick it here.</span>}
      </div>
      <div className="flex flex-col gap-1.5">
        <span className={label}>Version to send</span>
        <Segmented name="Version to send" value={props.mode} onPick={(mode) => set({ mode })} options={[["published", "Published"], ["draft", "Draft"]]} />
        <span className={hint}>Draft sends your latest unpublished changes. Use it only while testing.</span>
      </div>
      {chosen && chosen.status !== "PUBLISHED" && props.mode === "published" && (
        <Note warn>“{chosen.name}” isn’t published, so a Published send will fail. Publish it, or send the Draft while testing.</Note>
      )}
      <Text name="Button label" value={props.cta} max={30} req onChange={(cta) => set({ cta })} help="Meta advises 30 characters or less and no emoji." />
      <Text name="Opens on screen" value={props.screen} max={80} mono onChange={(screen) => set({ screen })} placeholder="First entry screen" help="A screen ID from the Flow, e.g. WELCOME. It must be an entry screen. Needed to prefill." />
      <div className="flex flex-col gap-2">
        <span className={label}>Prefill the first screen {optional}</span>
        {props.prefill.map((pf, i) => (
          <div key={i} className="flex flex-col gap-1.5">
            <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_auto] items-center gap-1.5">
              <input aria-label="Data field" value={pf.field} placeholder="field" onChange={(e) => set({ prefill: props.prefill.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)) })} className={`${field} font-mono text-xs`} />
              <input aria-label="Value" value={pf.value} placeholder="Value" onChange={(e) => set({ prefill: props.prefill.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)) })} className={field} />
              <button type="button" aria-label="Remove" onClick={() => set({ prefill: props.prefill.filter((_, j) => j !== i) })} className="cursor-pointer border-0 bg-transparent p-1 text-[var(--op-muted-2)]">×</button>
            </div>
            <VariablePicker value={pf.value} onInsert={(v) => set({ prefill: props.prefill.map((x, j) => (j === i ? { ...x, value: `${x.value}${v}`.slice(0, 500) } : x)) })} />
          </div>
        ))}
        {props.prefill.length < 20 && (
          <button type="button" onClick={() => set({ prefill: [...props.prefill, { field: "", value: "" }] })} className="min-h-8 cursor-pointer self-start rounded-full border border-dashed border-[#E2C3AE] bg-[var(--op-peach-4)] px-2.5 text-[11px] font-semibold text-[var(--op-rust)]">
            + Field
          </button>
        )}
        <span className={hint}>Field names must match the data the screen declares in its Flow JSON. Values can be variables.</span>
      </div>
      <Section title="Message" />
      <Text name="Header" value={props.header_text} max={60} onChange={(header_text) => set({ header_text })} placeholder="Optional" chips />
      <BodyFooter props={props} set={set} />
      <Reply
        type="send_flow"
        props={props}
        set={set}
        paths="Adds “Submitted”, “Other reply” and “No reply” paths."
        saves="every field the Flow sends back."
      >
        <ReplyFields fields={props.reply_fields} onChange={(reply_fields) => set({ reply_fields })} />
      </Reply>
    </>
  )
}

function CarouselFields({ props, set }: { props: MediaCarouselProps; set: Set }) {
  return (
    <>
      <BodyFooter props={props} set={set} />
      <div className="flex flex-col gap-1.5">
        <span className={label}>Card buttons</span>
        <Segmented name="Card buttons" value={props.button_type} onPick={(button_type) => set({ button_type })} options={[["url", "Link button"], ["reply", "Quick reply"]]} />
        <span className={hint}>Every card has the same kind of button. Quick replies come back as a message the flow doesn’t wait for yet.</span>
      </div>
      <Section title="Cards" />
      <Items<CarouselCard>
        name="Cards"
        items={props.cards}
        min={2}
        max={10}
        counter={`${props.cards.length} of 10`}
        addLabel="+ Add card"
        blank={() => ({ key: newId("c"), media_type: "image", media_url: "", text: "", button_label: "", url: "", reply_id: "" })}
        onChange={(cards) => set({ cards })}
        help="Each card shows an image (JPEG or PNG, up to 5 MB) or a video (MP4, up to 16 MB), from a public link."
        render={(c, update) => (
          <>
            <Segmented name="Card media" value={c.media_type} onPick={(media_type) => update({ media_type })} options={[["image", "Image"], ["video", "Video"]]} />
            <Text name={`${c.media_type === "image" ? "Image" : "Video"} link`} value={c.media_url} max={2048} req mono onChange={(media_url) => update({ media_url })} />
            <Text name="Card text" value={c.text} max={160} area rows={2} onChange={(text) => update({ text })} placeholder="Optional" help="Up to 2 line breaks." />
            <Text name={props.button_type === "url" ? "Button label" : "Button title"} value={c.button_label} max={20} req onChange={(button_label) => update({ button_label })} />
            {props.button_type === "url" ? (
              <Text name="Link" value={c.url} max={2000} req mono onChange={(url) => update({ url })} />
            ) : (
              <Text name="Reply ID" value={c.reply_id} max={256} req mono onChange={(reply_id) => update({ reply_id })} />
            )}
          </>
        )}
      />
      <Note>Carousels have no header or footer.</Note>
    </>
  )
}

export function CatalogSelect({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const { data: catalogs, error } = useMeta<MetaCatalog[]>("/flows/meta/catalogs")
  // One catalog connected: pick it.
  useEffect(() => {
    if (!value && catalogs?.length === 1) onChange(catalogs[0].id)
  }, [catalogs, value, onChange])
  if (error) return <Note warn>{error}</Note>
  if (catalogs?.length === 0) {
    return <Note warn>No catalog is connected to this WhatsApp account. Connect one in Commerce Manager, or in WhatsApp Manager → Catalog.</Note>
  }
  return (
    <div className="flex flex-col gap-1.5">
      <span className={label}>Catalog {required}</span>
      <Dropdown
        look="filled"
        size="lg"
        aria-label="Catalog"
        value={value}
        onChange={onChange}
        placeholder={catalogs === null ? "Loading catalogs…" : "Choose a catalog…"}
        empty="Loading catalogs…"
        options={(catalogs ?? []).map((c) => ({ value: c.id, label: c.name, hint: c.product_count != null ? `${c.product_count} items` : undefined }))}
      />
    </div>
  )
}

/** Search the catalog and pick products; `max` 1 behaves as a single choice. */
export function ProductPicker({ catalogId, picked, onChange, max, name }: {
  catalogId: string
  picked: CatalogProduct[]
  onChange: (products: CatalogProduct[]) => void
  max: number
  name: string
}) {
  const [q, setQ] = useState("")
  const [query, setQuery] = useState("")
  useEffect(() => {
    const t = setTimeout(() => setQuery(q), 300)
    return () => clearTimeout(t)
  }, [q])
  const { data: products, error } = useMeta<MetaProduct[]>(catalogId ? `/flows/meta/catalogs/${catalogId}/products?q=${encodeURIComponent(query)}` : null)
  if (!catalogId) return null
  const has = (id: string) => picked.some((p) => p.retailer_id === id)
  const toggle = (p: MetaProduct) => {
    if (has(p.retailer_id)) onChange(picked.filter((x) => x.retailer_id !== p.retailer_id))
    else if (max === 1) onChange([{ retailer_id: p.retailer_id, name: p.name }])
    else if (picked.length < max) onChange([...picked, { retailer_id: p.retailer_id, name: p.name }])
  }
  return (
    <div className="flex flex-col gap-2">
      <span className={label}>{name}</span>
      {picked.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {picked.map((p) => (
            <span key={p.retailer_id} className="flex items-center gap-1 rounded-full bg-[var(--op-peach-2)] py-[3px] pr-1.5 pl-2.5 text-xs font-semibold text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]">
              {p.name || p.retailer_id}
              <button type="button" aria-label={`Remove ${p.name || p.retailer_id}`} onClick={() => onChange(picked.filter((x) => x.retailer_id !== p.retailer_id))} className="cursor-pointer border-0 bg-transparent p-0 text-[var(--op-muted-2)]">×</button>
            </span>
          ))}
        </div>
      )}
      <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search products" aria-label="Search products" className={field} />
      <div className="flex max-h-[220px] flex-col gap-1 overflow-y-auto">
        {products === null && !error && <span className={hint}>Loading products…</span>}
        {error && <span className="text-[11px] text-[var(--op-warn)]">{error}</span>}
        {products?.length === 0 && <span className={hint}>No products match.</span>}
        {products?.map((p) => {
          const on = has(p.retailer_id)
          return (
            <button
              key={p.retailer_id}
              type="button"
              aria-pressed={on}
              onClick={() => toggle(p)}
              className={`flex cursor-pointer items-center gap-2.5 rounded-xl border-0 px-2 py-1.5 text-left ${on ? "bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1.5px_#E2560F]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1px_var(--op-line)]"}`}
            >
              {p.image_url ? <img src={p.image_url} alt="" loading="lazy" className="size-8 flex-none rounded-lg object-cover" /> : <span className="size-8 flex-none rounded-lg bg-[var(--op-chip)]" />}
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-[13px] font-semibold text-[var(--op-ink)]">{p.name}</span>
                <span className="truncate text-[11px] text-[var(--op-muted)]">{[p.price, `SKU ${p.retailer_id}`, p.availability !== "in stock" && p.availability].filter(Boolean).join(" · ")}</span>
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function ProductFields({ props, set }: { props: ProductProps; set: Set }) {
  return (
    <>
      <CatalogSelect value={props.catalog_id} onChange={(catalog_id) => set({ catalog_id, product: null })} />
      <ProductPicker name="Product" catalogId={props.catalog_id} max={1} picked={props.product ? [props.product] : []} onChange={(ps) => set({ product: ps[0] ?? null })} />
      <BodyFooter props={props} set={set} bodyRequired={false} />
      <Note>WhatsApp shows the product’s image, title and price with a “View” button.</Note>
    </>
  )
}

function ProductListFields({ props, set }: { props: ProductListProps; set: Set }) {
  const total = props.sections.reduce((a, s) => a + s.products.length, 0)
  return (
    <>
      <CatalogSelect value={props.catalog_id} onChange={(catalog_id) => set({ catalog_id, sections: props.sections.map((s) => ({ ...s, products: [] })) })} />
      <Text name="Header" value={props.header_text} max={60} req onChange={(header_text) => set({ header_text })} chips />
      <BodyFooter props={props} set={set} />
      <Section title="Products" />
      <Items
        name="Sections"
        items={props.sections}
        min={1}
        max={10}
        counter={`${total} of 30 products`}
        addLabel="+ Add section"
        blank={() => ({ key: newId("s"), title: "", products: [] })}
        onChange={(sections) => set({ sections })}
        help="Up to 30 products in total. WhatsApp drops products no longer in the catalog when sending."
        render={(s, update) => (
          <>
            <Text name="Section title" value={s.title} max={24} req onChange={(title) => update({ title })} />
            <ProductPicker name="Products" catalogId={props.catalog_id} max={30 - total + s.products.length} picked={s.products} onChange={(products) => update({ products })} />
          </>
        )}
      />
    </>
  )
}

function CatalogFields({ props, set }: { props: CatalogProps; set: Set }) {
  // The message uses the connected catalog; one is picked here only to browse for a thumbnail.
  const [browse, setBrowse] = useState("")
  return (
    <>
      <BodyFooter props={props} set={set} />
      <Section title="Thumbnail" />
      <CatalogSelect value={browse} onChange={setBrowse} />
      <ProductPicker name="Cover product (optional)" catalogId={browse} max={1} picked={props.thumbnail ? [props.thumbnail] : []} onChange={(ps) => set({ thumbnail: ps[0] ?? null })} />
      <Note>WhatsApp adds a fixed “View catalog” button that opens your catalog in the chat. Without a cover product it shows the catalog’s first item.</Note>
    </>
  )
}

function ProductCarouselFields({ props, set }: { props: ProductCarouselProps; set: Set }) {
  return (
    <>
      <CatalogSelect value={props.catalog_id} onChange={(catalog_id) => set({ catalog_id, products: [] })} />
      <BodyFooter props={props} set={set} />
      <ProductPicker name={`Products · ${props.products.length} of 10 (at least 2)`} catalogId={props.catalog_id} max={10} picked={props.products} onChange={(products) => set({ products })} />
      <Note>Product carousels have no header, footer or extra buttons.</Note>
    </>
  )
}

function AddressFields({ props, set }: { props: AddressRequestProps; set: Set }) {
  return (
    <>
      <Note warn>
        India only: for businesses in India messaging Indian (+91) numbers. WhatsApp versions that can’t show the form report it as failed after sending, so the run
        waits until “No reply”.
      </Note>
      <Text name="Header" value={props.header_text} max={60} onChange={(header_text) => set({ header_text })} placeholder="Optional" chips />
      <BodyFooter props={props} set={set} />
      <Section title="Form" />
      <div className="flex flex-col rounded-[14px] shadow-[inset_0_0_0_1px_var(--op-line)] [&>button:first-child]:border-t-0">
        <ToggleRow on={props.prefill_name} label="Prefill their name" hint="From the contact’s name, when OpenPing has one." onFlip={(on) => set({ prefill_name: on })} />
        <ToggleRow on={props.prefill_phone} label="Prefill their phone number" hint="The number they’re messaging from." onFlip={(on) => set({ prefill_phone: on })} />
      </div>
      <Reply
        type="send_address_request"
        props={props}
        set={set}
        paths="Adds “Submitted”, “Other reply” and “No reply” paths."
        saves="the full address and each part, like city and PIN code."
      />
    </>
  )
}
