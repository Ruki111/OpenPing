// Variables a step's text can use, offered from a menu so nobody types {{…}} by hand: the
// contact's details, the message that started the run, and answers earlier steps saved
// (save_as, kept for the rest of the run; see FlowWorkflow in the API).
import { createContext, useContext } from "react"

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuPortal,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

import { SAVE_AS_MAX, VARIABLES, type Catalog, type FlowNode, type FlowProps, type Graph, type WaitingProps } from "./-flow"

export type VariableItem = { token: string; label: string }
/** One saved answer: the step that asks, and the parts of the reply later steps can use. */
export type Answer = { name: string; step: string; items: VariableItem[] }
export type VariableScope = { answers: Answer[]; saved: string[] }

/** What each kind of reply keeps, by part ("" is the answer itself); mirrors messages.reply_of. */
const ANSWER_PARTS: Record<string, [string, string][]> = {
  send_question: [["", "Their answer"]],
  send_buttons: [["", "Button they tapped"], ["id", "Button’s reply ID"]],
  send_list: [["", "Row they picked"], ["id", "Row ID"], ["description", "Row description"]],
  send_location_request: [["", "Place"], ["latitude", "Latitude"], ["longitude", "Longitude"], ["name", "Place name"], ["address", "Place address"]],
  send_flow: [["", "All answers"]],
  send_template_message: [["", "Button they tapped"]],
  send_template_carousel: [["", "Button they tapped"]],
  send_template_offer: [["", "Button they tapped"]],
  send_template_coupon: [["", "Button they tapped"]],
  send_template_products: [["", "Button they tapped"]],
  send_template_call_permission: [["", "Allowed or Declined"]],
  send_template_otp: [["", "The code"]],
  send_address_request: [
    ["", "Full address"],
    ["name", "Name"],
    ["phone_number", "Phone number"],
    ["house_number", "House or flat"],
    ["floor_number", "Floor"],
    ["tower_number", "Tower"],
    ["building_name", "Building"],
    ["address", "Street"],
    ["landmark_area", "Landmark or area"],
    ["city", "City"],
    ["state", "State"],
    ["in_pin_code", "PIN code"],
  ],
}

/** A name for a step's answer before anyone types one: "size", "size_2", ... */
const SUGGESTED: Record<string, string> = {
  send_question: "answer",
  send_buttons: "choice",
  send_list: "choice",
  send_location_request: "location",
  send_flow: "form",
  send_address_request: "address",
  send_template_call_permission: "call_ok",
}

export function suggestAnswerName(type: string, taken: string[]): string {
  const base = SUGGESTED[type] ?? "answer"
  let name = base
  for (let i = 2; taken.includes(name); i++) name = `${base}_${i}`.slice(0, SAVE_AS_MAX)
  return name
}

const clip = (s: string, max = 32) => (s.length > max ? `${s.slice(0, max)}…` : s)

/** Steps a run can pass through before reaching this one (following edges backwards). */
function stepsBefore(graph: Graph, nodeId: string): Set<string> {
  const seen = new Set<string>()
  const queue = graph.edges.filter((e) => e.target === nodeId).map((e) => e.source)
  while (queue.length) {
    const id = queue.pop() as string
    if (seen.has(id)) continue
    seen.add(id)
    for (const e of graph.edges) if (e.target === id) queue.push(e.source)
  }
  return seen
}

/** Answers this step can use: from steps on the way to it, or from any step while it isn't connected yet. */
export function variableScope(graph: Graph, node: FlowNode | null, catalog: Catalog): VariableScope {
  const savers = graph.nodes.filter((n) => {
    const p = n.properties as Partial<WaitingProps> & { code_source?: string }
    // A one-time password step keeps the code it generates (SendOtpProperties).
    return ANSWER_PARTS[n.type] && (p.wait_for_reply || p.code_source === "generate") && p.save_as
  })
  const saved = [...new Set(savers.map((n) => (n.properties as WaitingProps).save_as))].sort()
  if (!node) return { answers: [], saved }
  const before = stepsBefore(graph, node.id)
  const connected = before.size > 0
  const answers: Answer[] = []
  for (const n of savers) {
    if (connected ? !before.has(n.id) : n.id === node.id) continue
    const p = n.properties as WaitingProps & { text?: string; body?: unknown; template_name?: string }
    const name = p.save_as
    let parts = ANSWER_PARTS[n.type]
    if (n.type === "send_flow") parts = [...parts, ...(n.properties as FlowProps).reply_fields.map((f): [string, string] => [f, f.replace(/_/g, " ")])]
    const items = parts.map(([part, label]) => ({ token: part ? `vars.${name}.${part}` : `vars.${name}`, label }))
    // Its text as it reads, variables by name: Hi ‹First name›, ...
    // Template steps' body is the template's values, so they go by the template's name.
    const said = (p.template_name ?? p.text ?? (typeof p.body === "string" ? p.body : "")).replace(TOKEN, (_, t: string) => `‹${VARIABLES.find(([v]) => v === t)?.[1] ?? t.replace(/^vars\./, "")}›`).trim()
    const step = `${catalog[n.type]?.label ?? n.type}${said ? ` · “${clip(said)}”` : ""}`
    const same = answers.find((a) => a.name === name)
    // Two steps saving the same name (e.g. asking again) are one answer: the latest reply.
    if (same) same.items.push(...items.filter((i) => !same.items.some((x) => x.token === i.token)))
    else answers.push({ name, step, items })
  }
  return { answers, saved }
}

export const Variables = createContext<VariableScope>({ answers: [], saved: [] })

const TOKEN = /\{\{\s*([a-z_][a-z0-9_.]*)\s*(?:\|([^{}]*))?\}\}/g

/** What a {{variable}} is called in the builder, or null if this step can't use it. */
function describe(token: string, scope: VariableScope): string | null {
  const fixed = VARIABLES.find(([v]) => v === token)
  if (fixed) return fixed[1]
  for (const a of scope.answers) {
    const item = a.items.find((i) => i.token === token)
    if (item) return `${a.name}: ${item.label}`
  }
  const saved = /^vars\.([a-z][a-z0-9_]*)(?:\.([a-z0-9_]+))?$/.exec(token)
  if (saved && scope.saved.includes(saved[1])) return `${saved[1]}${saved[2] ? `: ${saved[2].replace(/_/g, " ")}` : ""}`
  return null
}

const menu = "op-app min-w-64 rounded-2xl border-[var(--op-line)] p-1.5 shadow-[0_18px_40px_rgba(20,20,20,0.14)]"
const item = "cursor-pointer rounded-xl px-2.5 py-1.5 text-[13px] focus:bg-[var(--op-peach-2)]"
const heading = "px-2.5 pt-1.5 pb-1 text-[11px] font-semibold tracking-[0.02em] text-[var(--op-muted)] uppercase"

/** "Insert variable" menu plus the variables the text already uses, by name. value: the field's
 *  current text; onInsert gets "{{token}}" to put at the cursor. */
export function VariablePicker({ value, onInsert }: { value: string; onInsert: (text: string) => void }) {
  const scope = useContext(Variables)
  const used = [...new Map([...value.matchAll(TOKEN)].map((m) => [m[1], m[2]?.trim() ?? ""])).entries()]
  const put = (token: string) => onInsert(`{{${token}}}`)

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger className="flex min-h-8 cursor-pointer items-center gap-1 rounded-full border-0 bg-[var(--op-peach)] px-2.5 text-[11px] font-semibold text-[var(--op-rust-2)]">
          <span aria-hidden="true" className="text-[13px] leading-none">+</span> Insert variable
        </DropdownMenuTrigger>
        <DropdownMenuContent className={menu}>
          <DropdownMenuLabel className={heading}>Contact</DropdownMenuLabel>
          {VARIABLES.filter(([v]) => v.startsWith("contact.")).map(([v, name]) => (
            <DropdownMenuItem key={v} className={item} onSelect={() => put(v)}>{name}</DropdownMenuItem>
          ))}
          <DropdownMenuSeparator className="mx-1 my-1 bg-[var(--op-line-2)]" />
          <DropdownMenuLabel className={heading}>This conversation</DropdownMenuLabel>
          <DropdownMenuItem className={item} onSelect={() => put("trigger.text")}>
            <span className="flex flex-col">
              <span>Message that started the flow</span>
              <span className="text-[11px] text-[var(--op-muted)]">What they wrote to trigger it</span>
            </span>
          </DropdownMenuItem>
          <DropdownMenuSeparator className="mx-1 my-1 bg-[var(--op-line-2)]" />
          <DropdownMenuLabel className={heading}>Saved answers</DropdownMenuLabel>
          {scope.answers.length === 0 && (
            <div className="max-w-64 px-2.5 py-1.5 text-[12px] leading-[1.45] text-[var(--op-muted)]">
              None yet. Turn on “Save the answer” on a question, buttons, list or form step before this one.
            </div>
          )}
          {scope.answers.map((a) => (
            <DropdownMenuSub key={a.name}>
              <DropdownMenuSubTrigger className={item}>
                <span className="flex min-w-0 flex-col">
                  <span className="font-mono text-[12px]">{a.name}</span>
                  <span className="truncate text-[11px] text-[var(--op-muted)]">{a.step}</span>
                </span>
              </DropdownMenuSubTrigger>
              <DropdownMenuPortal>
                <DropdownMenuSubContent className={menu}>
                  {a.items.map((i) => (
                    <DropdownMenuItem key={i.token} className={item} onSelect={() => put(i.token)}>{i.label}</DropdownMenuItem>
                  ))}
                </DropdownMenuSubContent>
              </DropdownMenuPortal>
            </DropdownMenuSub>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      {used.map(([token, fallback]) => {
        const name = describe(token, scope)
        return (
          <span
            key={token}
            title={`{{${token}}}${fallback ? `, or “${fallback}” when empty` : ""}`}
            className={`rounded-full px-2 py-1 text-[11px] font-medium ${name ? "bg-[var(--op-chip)] text-[var(--op-ink-2)]" : "bg-[var(--op-warn-bg)] text-[var(--op-warn)]"}`}
          >
            {name ?? `Unknown: ${token}`}
            {fallback ? <span className="text-[var(--op-muted)]"> · else “{fallback}”</span> : null}
          </span>
        )
      })}
    </div>
  )
}

/** Where an insert goes: the cursor once the field has been clicked into (see touch), else the end. */
export function selection(el: HTMLInputElement | HTMLTextAreaElement | null, value: string): [number, number] {
  return el?.dataset.touched ? [el.selectionStart ?? value.length, el.selectionEnd ?? value.length] : [value.length, value.length]
}

/** onFocus for a field that takes inserts, so they go at its cursor from then on. */
export const touch = (e: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>) => {
  e.currentTarget.dataset.touched = "1"
}

/** Puts text at the cursor of a field, keeping it under max; returns the new value, or null if it won't fit. */
export function insertAtCursor(el: HTMLInputElement | HTMLTextAreaElement | null, value: string, text: string, max: number): string | null {
  const [start, end] = selection(el, value)
  const next = value.slice(0, start) + text + value.slice(end)
  if (next.length > max) return null
  requestAnimationFrame(() => {
    el?.focus()
    el?.setSelectionRange(start + text.length, start + text.length)
  })
  return next
}
