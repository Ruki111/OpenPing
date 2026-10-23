// Flow builder types and helpers. The node catalog (GET /flows/node-catalog) is the source of
// truth for node kinds, ports and default properties; the panels here only render them.
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

export type FlowNode = { id: string; type: string; position: { x: number; y: number }; properties: Record<string, unknown> }
export type FlowEdge = { id: string; source: string; source_port: string; target: string }
export type Graph = { nodes: FlowNode[]; edges: FlowEdge[] }
export type Problem = { node_id: string | null; message: string }
export type Flow = {
  id: number
  name: string
  status: "draft" | "live"
  graph: Graph
  problems: Problem[]
  updated_at: string
}
export type CatalogEntry = { kind: "trigger" | "action"; label: string; outputs: string[]; defaults: Record<string, unknown> }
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
}
export type TemplateProps = { template_name: string; language_code: string; components: TemplateParamComponent[] }
type TemplateParamComponent = { type: "body"; parameters: { type: "text"; text: string; parameter_name?: string }[] }

export type Template = {
  id: number
  name: string
  category: string
  language: string
  status: string
  components: {
    type?: string
    unsupported?: boolean
    header?: { format?: string; text?: string }
    body?: { text?: string }
    footer?: { text?: string }
    buttons?: { type?: string; text?: string; url?: string }[]
  }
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
  send_template_message:
    "M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4",
}

export const NODE_W = 260

export function newId(prefix: string) {
  return `${prefix}_${Math.random().toString(36).slice(2, 9)}`
}

/** A fresh flow: just the keyword trigger, waiting for its keywords. */
export function starterGraph(catalog: Catalog): Graph {
  return { nodes: [{ id: "trigger", type: "keyword_trigger", position: { x: 0, y: 0 }, properties: { ...catalog.keyword_trigger.defaults } }], edges: [] }
}

/** Mirrors the API's FlowGraph.problems() so warnings update while editing; the API still
 *  enforces them when a flow goes live. Keyed by node id. */
export function localProblems(graph: Graph, catalog: Catalog): Map<string, string> {
  const out = new Map<string, string>()
  for (const n of graph.nodes) {
    if (n.type === "keyword_trigger") {
      const p = n.properties as KeywordProps
      if (!p.keywords.some((k) => k.trim())) out.set(n.id, "Add at least one keyword")
      else if (!p.look_in.length) out.set(n.id, "Pick at least one place to look for keywords")
      else if (!graph.edges.some((e) => e.source === n.id)) out.set(n.id, "Connect the trigger to a step")
    } else if (n.type === "send_template_message") {
      const p = n.properties as TemplateProps
      if (!p.template_name || !p.language_code) out.set(n.id, "Choose a template")
      else if (bodyValues(p).some((v) => !v.trim())) out.set(n.id, "Fill in every template variable")
    } else if (!catalog[n.type]) {
      out.set(n.id, "Unknown step type")
    }
  }
  return out
}

const VARIABLE =/\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g

export function variableTokens(text = ""): string[] {
  return [...new Set([...text.matchAll(VARIABLE)].map((m) => m[1]))]
}

/** Why a flow can't send this template yet, or null. Flows only fill body text variables for now. */
export function unsupportedReason(t: Template): string | null {
  const c = t.components ?? {}
  if ((c.type ?? "STANDARD") !== "STANDARD" || c.unsupported) return "special template type"
  if (c.header && (c.header.format !== "TEXT" || variableTokens(c.header.text).length)) return "media or variable header"
  if ((c.buttons ?? []).some((b) => b.type === "COPY_CODE" || (b.type === "URL" && variableTokens(b.url).length))) {
    return "button with a variable"
  }
  return null
}

/** Meta send components for the body variables, in token order. */
export function bodyComponents(tokens: string[], values: string[]): TemplateParamComponent[] {
  if (!tokens.length) return []
  const named = !/^\d+$/.test(tokens[0])
  return [{
    type: "body",
    parameters: tokens.map((token, i) => ({ type: "text", text: values[i] ?? "", ...(named ? { parameter_name: token } : {}) })),
  }]
}

export function bodyValues(props: TemplateProps): string[] {
  return props.components.find((c) => c.type === "body")?.parameters.map((p) => p.text) ?? []
}
