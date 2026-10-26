// Right-hand panel: settings for the selected step, or the flow's to-do list when nothing is selected.
import { useState } from "react"

import { TemplatePreview } from "@/components/template-preview"

import { MessagePanel } from "./-message-panel"

import {
  ICONS,
  bodyComponents,
  bodyValues,
  unsupportedReason,
  variableTokens,
  type Catalog,
  type FlowNode,
  type KeywordProps,
  type Media,
  type MatchMode,
  type Source,
  type Template,
  type TemplateProps,
} from "./-flow"

type Props = {
  node: FlowNode | null
  catalog: Catalog
  templates: Template[]
  problems: Map<string, string>
  media: Map<number, Media>
  onMedia: (files: Media[]) => void
  onChange: (properties: Record<string, unknown>) => void
  onDelete: () => void
}

export const label = "text-xs font-semibold text-[var(--op-ink-2)]"
const well = "rounded-2xl bg-[var(--op-field)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]"

export function Inspector({ node, catalog, templates, problems, media, onMedia, onChange, onDelete }: Props) {
  return (
    <aside aria-label="Inspector" className="flex w-[340px] flex-none flex-col overflow-hidden rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)]">
      <div className="flex flex-1 flex-col gap-[18px] overflow-y-auto px-4 pt-4 pb-5">
        {!node && <Overview problems={problems} />}
        {node?.type === "keyword_trigger" && (
          <KeywordPanel props={node.properties as KeywordProps} onChange={onChange} />
        )}
        {node?.type === "send_template_message" && (
          <TemplatePanel props={node.properties as TemplateProps} templates={templates} onChange={onChange} onDelete={onDelete} />
        )}
        {node && catalog[node.type]?.window === "session" && (
          <MessagePanel
            key={node.id}
            node={node}
            entry={catalog[node.type]}
            templates={templates}
            media={media}
            onMedia={onMedia}
            problem={problems.get(node.id)}
            onChange={onChange}
            onDelete={onDelete}
          />
        )}
        {node && !catalog[node.type] && <p className="m-0 text-sm text-[var(--op-muted)]">This step type is no longer available.</p>}
      </div>
    </aside>
  )
}

export function Heading({ kicker, title, icon, hero, session, onDelete }: {
  kicker: string
  title: string
  icon: string
  hero?: boolean
  session?: boolean
  onDelete?: () => void
}) {
  const tile = hero
    ? { borderRadius: 20, background: "linear-gradient(150deg, #C8470B, #7C2D12)" }
    : session
      ? { borderRadius: 20, background: "var(--op-peach)" }
      : { borderRadius: 12, background: "#7C2D12" }
  return (
    <div className="flex items-center gap-3">
      <span className="flex size-10 flex-none items-center justify-center" style={tile}>
        <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke={session ? "var(--op-rust)" : "#FFFFFF"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={icon} /></svg>
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-xs text-[var(--op-muted)]">{kicker}</div>
        <div className="op-display text-lg font-semibold tracking-[-0.025em]">{title}</div>
      </div>
      {onDelete && (
        <button
          type="button"
          onClick={onDelete}
          aria-label="Delete this step"
          title="Delete step"
          className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--op-bad-bg)] shadow-[inset_0_0_0_1px_var(--op-bad-line)]"
        >
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-bad)" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13" /></svg>
        </button>
      )}
    </div>
  )
}

function Overview({ problems }: { problems: Map<string, string> }) {
  return (
    <>
      <div>
        <div className="text-xs text-[var(--op-muted)]">Flow</div>
        <div className="op-display text-lg font-semibold tracking-[-0.025em]">{problems.size ? "Almost there" : "Ready to go live"}</div>
      </div>
      {problems.size > 0 ? (
        <div className="flex flex-col gap-2">
          <span className={label}>Before it can go live</span>
          {[...problems.values()].map((p, i) => (
            <div key={i} className="flex items-start gap-2 rounded-xl bg-[var(--op-warn-bg)] px-3 py-2.5 text-[13px] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">
              <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mt-0.5 flex-none"><path d="M12 4 2.8 19.5h18.4zM12 10v4M12 16.8v.2" /></svg>
              {p}
            </div>
          ))}
        </div>
      ) : (
        <p className="m-0 text-sm leading-relaxed text-[var(--op-muted)]">Every step is set up. Save, then switch the flow live.</p>
      )}
      <p className="m-0 text-sm leading-relaxed text-[var(--op-muted)]">
        Select a step to edit it. Drag steps in from the left, and drag the orange dot under a step onto another step to connect them.
      </p>
    </>
  )
}

const MODES: [MatchMode, string, string][] = [
  ["exact", "Exact", "The whole message equals a keyword, after normalising."],
  ["contains", "Contains", "The keyword appears anywhere in the message. Most forgiving, best default."],
  ["starts", "Starts", "The message begins with a keyword, e.g. “price for 2 people”."],
  ["regex", "Regex", "Advanced: a pattern such as ^(price|plans?)\\b. Each keyword is one pattern."],
]
const TOGGLES: [keyof KeywordProps, string, string][] = [
  ["whole_words", "Whole words only", "“price” won’t match “priceless”"],
  ["ignore_case_accents", "Ignore case and accents", "“Précio” matches “precio”"],
  ["ignore_spaces_emoji", "Ignore extra spaces and emoji", "“ pricing 💰 ” matches “pricing”"],
]
const SOURCES: [Source, string][] = [
  ["text", "Text"],
  ["button_reply", "Button replies"],
  ["list_reply", "List replies"],
  ["media_caption", "Media captions"],
]

function KeywordPanel({ props, onChange }: { props: KeywordProps; onChange: (p: KeywordProps) => void }) {
  const [draft, setDraft] = useState("")
  const set = (patch: Partial<KeywordProps>) => onChange({ ...props, ...patch })

  const add = () => {
    const words = draft.split(",").map((w) => w.trim()).filter((w) => w && !props.keywords.includes(w))
    if (words.length) set({ keywords: [...props.keywords, ...words] })
    setDraft("")
  }

  return (
    <>
      <Heading kicker="Trigger" title="Keyword match" icon={ICONS.keyword_trigger} hero />

      <div className="flex flex-col gap-2">
        <div className="flex items-baseline justify-between"><span className={label}>Keywords</span><span className="text-[11px] text-[var(--op-muted)]">Any one matches</span></div>
        <div className={`flex flex-wrap gap-1.5 p-2 ${well}`}>
          {props.keywords.map((k) => (
            <span key={k} className="flex items-center gap-1 rounded-full bg-[var(--op-card)] py-[3px] pr-1.5 pl-2.5 text-xs font-semibold shadow-[0_1px_1.5px_rgba(20,20,20,0.1)]">
              {k}
              <button
                type="button"
                onClick={() => set({ keywords: props.keywords.filter((x) => x !== k) })}
                aria-label={`Remove ${k}`}
                className="cursor-pointer border-0 bg-transparent p-0 text-[var(--op-muted-2)]"
              >
                ×
              </button>
            </span>
          ))}
          <label className="flex min-w-20 flex-1">
            <span className="sr-only">Add keyword</span>
            <input
              type="text"
              value={draft}
              placeholder="Add keyword…"
              onChange={(e) => setDraft(e.target.value)}
              onBlur={add}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === ",") {
                  e.preventDefault()
                  add()
                } else if (e.key === "Backspace" && !draft && props.keywords.length) {
                  set({ keywords: props.keywords.slice(0, -1) })
                }
              }}
              className="min-w-0 flex-1 border-0 bg-transparent px-1 py-[3px] text-xs text-[var(--op-ink)] outline-none"
            />
          </label>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <span className={label}>Match when the message</span>
        <div role="radiogroup" aria-label="Match mode" className="grid grid-cols-4 rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]">
          {MODES.map(([id, text]) => {
            const on = props.match_mode === id
            return (
              <button
                key={id}
                type="button"
                role="radio"
                aria-checked={on}
                onClick={() => set({ match_mode: id })}
                className={`min-h-8 cursor-pointer rounded-full border-0 text-xs font-semibold text-[var(--op-ink)] ${on ? "bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent"}`}
              >
                {text}
              </button>
            )
          })}
        </div>
        <div className="text-xs leading-relaxed text-[var(--op-muted)]">{MODES.find((m) => m[0] === props.match_mode)?.[2]}</div>
        <div className="flex flex-col rounded-[14px] shadow-[inset_0_0_0_1px_var(--op-line)]">
          {TOGGLES.map(([key, text, hint]) => {
            const on = !!props[key]
            return (
              <button
                key={key}
                type="button"
                role="switch"
                aria-checked={on}
                onClick={() => set({ [key]: !on } as Partial<KeywordProps>)}
                className="flex min-h-11 cursor-pointer items-center gap-2.5 border-0 border-b border-[var(--op-chip)] bg-transparent px-3 text-left last:border-b-0"
              >
                <span className="flex flex-1 flex-col"><span className="text-[13px] font-medium text-[var(--op-ink)]">{text}</span><span className="text-[11px] text-[var(--op-muted)]">{hint}</span></span>
                <Switch on={on} />
              </button>
            )
          })}
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <span className={label}>Look for keywords in</span>
        <div className="flex flex-wrap gap-1.5">
          {SOURCES.map(([id, text]) => {
            const on = props.look_in.includes(id)
            return (
              <button
                key={id}
                type="button"
                aria-pressed={on}
                onClick={() => set({ look_in: on ? props.look_in.filter((s) => s !== id) : [...props.look_in, id] })}
                className={`flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border-0 py-0 pr-3 pl-2 text-xs font-semibold ${on ? "bg-[var(--op-peach-2)] text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-[var(--op-card)] text-[var(--op-ink-3)] shadow-[inset_0_0_0_1px_var(--op-line-4)]"}`}
              >
                <span className={`flex size-4 items-center justify-center rounded-full ${on ? "bg-[#E2560F]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1.5px_#C7C7CC]"}`}>
                  <svg aria-hidden="true" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke={on ? "#FFFFFF" : "transparent"} strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
                </span>
                {text}
              </button>
            )
          })}
        </div>
      </div>

      <div className="px-0.5 text-[11px] leading-normal text-[var(--op-muted)]">
        STOP, UNSUBSCRIBE and similar opt-out words are handled before any flow, so they can't be used as keywords.
      </div>
    </>
  )
}

export function Switch({ on }: { on: boolean }) {
  return (
    <span className="relative h-5 w-[34px] flex-none rounded-[10px] transition-colors" style={{ background: on ? "#E2560F" : "#D1D1D6" }}>
      <span className="absolute top-0.5 size-4 rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.25)] transition-[left]" style={{ left: on ? 16 : 2 }} />
    </span>
  )
}

function TemplatePanel({ props, templates, onChange, onDelete }: {
  props: TemplateProps
  templates: Template[]
  onChange: (p: TemplateProps) => void
  onDelete: () => void
}) {
  return (
    <>
      <Heading kicker="Template" title="Template message" icon={ICONS.send_template_message} onDelete={onDelete} />
      <TemplateFields id="flow-template" props={props} templates={templates} onChange={onChange} />
    </>
  )
}

/** Approved-template picker with its preview and body variables. Also a message step's fallback. */
export function TemplateFields({ id, props, templates, onChange }: {
  id: string
  props: TemplateProps
  templates: Template[]
  onChange: (p: TemplateProps) => void
}) {
  const key = (t: { name: string; language: string }) => `${t.name}|${t.language}`
  const selected = templates.find((t) => t.name === props.template_name && t.language === props.language_code)
  const body = selected?.components?.body?.text ?? ""
  const tokens = variableTokens(body)
  const values = bodyValues(props)

  const pick = (value: string) => {
    const t = templates.find((x) => key(x) === value)
    if (!t) return onChange({ template_name: "", language_code: "", components: [] })
    const fresh = variableTokens(t.components?.body?.text)
    onChange({ template_name: t.name, language_code: t.language, components: bodyComponents(fresh, fresh.map(() => "")) })
  }

  const setValue = (i: number, value: string) => {
    const next = tokens.map((_, j) => (j === i ? value : (values[j] ?? "")))
    onChange({ ...props, components: bodyComponents(tokens, next) })
  }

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
          <option value="">{templates.length ? "Choose an approved template…" : "No approved templates yet"}</option>
          {templates.map((t) => {
            const reason = unsupportedReason(t)
            return (
              <option key={key(t)} value={key(t)} disabled={!!reason}>
                {t.name} · {t.language}{reason ? ` (not supported yet: ${reason})` : ""}
              </option>
            )
          })}
        </select>
        {props.template_name && !selected && (
          <div className="rounded-xl bg-[var(--op-warn-bg)] px-3 py-2 text-xs text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">
            “{props.template_name}” ({props.language_code}) is no longer an approved template. Pick another.
          </div>
        )}
        <div className="text-xs leading-relaxed text-[var(--op-muted)]">
          Templates can be sent anytime, even outside the 24-hour reply window. Only approved templates are listed.
        </div>
      </div>

      {selected && (
        <div className="flex flex-col gap-2">
          <span className={label}>Preview</span>
          <TemplatePreview components={selected.components} values={{ body: Object.fromEntries(tokens.map((token, i) => [token, values[i] ?? ""])) }} />
        </div>
      )}

      {tokens.length > 0 && (
        <div className="flex flex-col gap-2">
          <span className={label}>Variables</span>
          {tokens.map((token, i) => (
            <label key={token} className="flex items-center gap-2">
              <span className="w-16 flex-none font-mono text-xs text-[var(--op-muted)]">{`{{${token}}}`}</span>
              <input
                type="text"
                value={values[i] ?? ""}
                onChange={(e) => setValue(i, e.target.value)}
                placeholder="Text to send"
                className="min-h-9 min-w-0 flex-1 rounded-xl border-0 bg-[var(--op-field)] px-3 text-sm text-[var(--op-ink)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] outline-none"
              />
            </label>
          ))}
          <div className="text-xs leading-relaxed text-[var(--op-muted)]">Every contact gets the same text for now.</div>
        </div>
      )}
    </>
  )
}
