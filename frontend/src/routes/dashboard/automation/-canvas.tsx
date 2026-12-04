// The flow canvas: pan (drag background), zoom (scroll), move steps, drag a port onto a step to
// connect, click a connection to select it, Delete removes the selection. Ported from the design.
import { useCallback, useEffect, useRef, useState } from "react"

import {
  ICONS,
  MEDIA_NODES,
  NODE_W,
  formatSize,
  nodeWidth,
  portLabel,
  portsOf,
  newId,
  pauseText,
  tileStyle,
  type Catalog,
  type ContactsProps,
  type CtaUrlProps,
  type FlowProps,
  type ListProps,
  type MediaCarouselProps,
  type ProductCarouselProps,
  type ProductListProps,
  type ProductProps,
  type QuestionProps,
  type WaitingProps,
  type FlowNode,
  type Graph,
  type KeywordProps,
  type LocationProps,
  type Media,
  type MediaProps,
  type SessionProps,
  type Template,
  type TemplateProps,
  type TextProps,
} from "./-flow"
import { findTemplate, templateSummary } from "./-template-steps"

export const DRAG_TYPE = "application/x-openping-step"

type View = { x: number; y: number; k: number }
type Drag =
  | { kind: "pan"; sx: number; sy: number; vx: number; vy: number }
  | { kind: "node"; id: string; sx: number; sy: number; ox: number; oy: number }
  | { kind: "link"; from: string; port: string }

export type Selection = { node: string | null; edge: string | null }

type Props = {
  graph: Graph
  catalog: Catalog
  templates: Template[]
  problems: Map<string, string>
  media: Map<string, Media>
  selection: Selection
  onSelect: (selection: Selection) => void
  onChange: (graph: Graph) => void
  onDropStep: (type: string, at: { x: number; y: number }) => void
}

const FALLBACK_H = 110
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
const curve = (x1: number, y1: number, x2: number, y2: number) => {
  const dy = Math.max(40, Math.abs(y2 - y1) / 2)
  return `M${x1} ${y1} C${x1} ${y1 + dy} ${x2} ${y2 - dy} ${x2} ${y2}`
}

// Arrowheads: every link enters its step from above, so the head points down at the step's input dot.
const ARROW_GAP = 7 // from the tip to the step's top edge, clear of the input dot
const ARROW_LEN = 10
const arrowHead = (x: number, y: number) => {
  const tip = y - ARROW_GAP
  return `M${x - 6} ${tip - ARROW_LEN} L${x} ${tip} L${x + 6} ${tip - ARROW_LEN} Z`
}

const PORT_HINTS: Record<string, string> = {
  error: "Where to go if it couldn't be sent. Leave empty to end the flow there",
  other: "Where to go if they reply with something else",
  timeout: "Where to go if they don't reply in time",
}

type PortTone = { dot: string; bg: string; fg: string; line: string; edge: string; dash?: string }
const TONES: Record<"answer" | "good" | "grey" | "wait" | "bad", PortTone> = {
  answer: { dot: "#E2560F", bg: "var(--op-peach-2)", fg: "var(--op-rust)", line: "var(--op-peach-line)", edge: "#C9B6A8" },
  good: { dot: "#22A04B", bg: "var(--op-ok-bg)", fg: "var(--op-ok)", line: "var(--op-ok-line)", edge: "#9FCFAE" },
  grey: { dot: "#AEAEB2", bg: "var(--op-chip)", fg: "var(--op-ink-3)", line: "var(--op-line-4)", edge: "#C7C7CC" },
  wait: { dot: "#E0A100", bg: "var(--op-warn-bg)", fg: "var(--op-warn)", line: "var(--op-warn-line)", edge: "#E2B293", dash: "6 5" },
  bad: { dot: "#D93636", bg: "var(--op-bad-bg)", fg: "var(--op-bad)", line: "var(--op-bad-line)", edge: "#E8A9A9", dash: "6 5" },
}

/** Colours for steps with more than one way out: answers orange, shared/submitted green,
 *  other replies grey, no reply amber, not sent red. */
function portTone(port: string): PortTone {
  if (port === "shared" || port === "submitted" || port === "allowed") return TONES.good
  if (port === "other" || port === "declined") return TONES.grey
  if (port === "timeout") return TONES.wait
  if (port === "error") return TONES.bad
  return TONES.answer
}

export function Canvas({ graph, catalog, templates, problems, media, selection, onSelect, onChange, onDropStep }: Props) {
  const vp = useRef<HTMLElement>(null)
  const els = useRef(new Map<string, HTMLDivElement>())
  const observer = useRef<ResizeObserver | null>(null)
  const [heights, setHeights] = useState<Record<string, number>>({})
  const [view, setView] = useState<View>({ x: 60, y: 60, k: 0.9 })
  const [drag, setDrag] = useState<Drag | null>(null)
  const [temp, setTemp] = useState<{ x: number; y: number } | null>(null)
  const [dropping, setDropping] = useState(false)

  // Cards size to their content; measure them so ports and edges sit on the real edges.
  useEffect(() => {
    const ro = new ResizeObserver((entries) =>
      setHeights((prev) => {
        let next = prev
        for (const entry of entries) {
          const el = entry.target as HTMLElement
          const id = el.dataset.nodeId!
          if (prev[id] !== el.offsetHeight) {
            if (next === prev) next = { ...prev }
            next[id] = el.offsetHeight
          }
        }
        return next
      }),
    )
    observer.current = ro
    els.current.forEach((el) => ro.observe(el))
    return () => ro.disconnect()
  }, [])

  const h = (id: string) => heights[id] ?? FALLBACK_H
  const outsOf = (n: FlowNode) => portsOf(n, catalog)
  const w = (n: FlowNode) => nodeWidth(n, catalog)
  const portAt = (n: FlowNode, port: string) => {
    const outs = outsOf(n)
    const i = Math.max(0, outs.indexOf(port))
    return { x: n.position.x + (w(n) * (i + 1)) / (outs.length + 1), y: n.position.y + h(n.id) }
  }

  const toWorld = (cx: number, cy: number) => {
    const r = vp.current!.getBoundingClientRect()
    return { x: (cx - r.left - view.x) / view.k, y: (cy - r.top - view.y) / view.k }
  }

  const fit = useCallback(() => {
    const el = vp.current
    if (!el || !graph.nodes.length) return
    const xs = graph.nodes.map((n) => n.position.x)
    const ys = graph.nodes.map((n) => n.position.y)
    const x0 = Math.min(...xs), y0 = Math.min(...ys)
    const x1 = Math.max(...graph.nodes.map((n) => n.position.x + nodeWidth(n, catalog)))
    const y1 = Math.max(...graph.nodes.map((n) => n.position.y + (heights[n.id] ?? FALLBACK_H)))
    const pad = 80
    const k = clamp(Math.min((el.clientWidth - pad * 2) / (x1 - x0), (el.clientHeight - pad * 2) / (y1 - y0)), 0.3, 1)
    setView({ k, x: (el.clientWidth - (x1 - x0) * k) / 2 - x0 * k, y: Math.max(pad, (el.clientHeight - (y1 - y0) * k) / 2) - y0 * k })
  }, [graph.nodes, heights, catalog])

  // Fit once, after the first measure.
  const fitted = useRef(false)
  useEffect(() => {
    if (!fitted.current && Object.keys(heights).length) {
      fitted.current = true
      fit()
    }
  }, [heights, fit])

  // Wheel zoom around the cursor; needs a non-passive listener to stop the page scrolling.
  useEffect(() => {
    const el = vp.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const r = el.getBoundingClientRect()
      const mx = e.clientX - r.left, my = e.clientY - r.top
      setView((v) => {
        const k = clamp(v.k * Math.exp(-e.deltaY * 0.0015), 0.3, 1.8)
        return { k, x: mx - ((mx - v.x) * k) / v.k, y: my - ((my - v.y) * k) / v.k }
      })
    }
    el.addEventListener("wheel", onWheel, { passive: false })
    return () => el.removeEventListener("wheel", onWheel)
  }, [])

  const zoomBy = (f: number) => {
    const el = vp.current!
    const mx = el.clientWidth / 2, my = el.clientHeight / 2
    setView((v) => {
      const k = clamp(v.k * f, 0.3, 1.8)
      return { k, x: mx - ((mx - v.x) * k) / v.k, y: my - ((my - v.y) * k) / v.k }
    })
  }

  const capture = (e: React.PointerEvent) => vp.current?.setPointerCapture(e.pointerId)

  const onBgDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("[data-nodrag]")) return
    capture(e)
    setDrag({ kind: "pan", sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y })
    onSelect({ node: null, edge: null })
  }

  const onNodeDown = (e: React.PointerEvent, n: FlowNode) => {
    if ((e.target as HTMLElement).closest("[data-nodrag]")) return
    e.stopPropagation()
    capture(e)
    vp.current?.focus()
    onSelect({ node: n.id, edge: null })
    setDrag({ kind: "node", id: n.id, sx: e.clientX, sy: e.clientY, ox: n.position.x, oy: n.position.y })
  }

  const onPortDown = (e: React.PointerEvent, n: FlowNode, port: string) => {
    e.stopPropagation()
    capture(e)
    setDrag({ kind: "link", from: n.id, port })
    setTemp(toWorld(e.clientX, e.clientY))
  }

  const onMove = (e: React.PointerEvent) => {
    if (!drag) return
    if (drag.kind === "pan") {
      setView((v) => ({ ...v, x: drag.vx + e.clientX - drag.sx, y: drag.vy + e.clientY - drag.sy }))
    } else if (drag.kind === "node") {
      const x = Math.round(drag.ox + (e.clientX - drag.sx) / view.k)
      const y = Math.round(drag.oy + (e.clientY - drag.sy) / view.k)
      onChange({ ...graph, nodes: graph.nodes.map((n) => (n.id === drag.id ? { ...n, position: { x, y } } : n)) })
    } else {
      setTemp(toWorld(e.clientX, e.clientY))
    }
  }

  const onUp = (e: React.PointerEvent) => {
    if (drag?.kind === "link") {
      const p = toWorld(e.clientX, e.clientY)
      const target = graph.nodes.find(
        (n) =>
          n.id !== drag.from &&
          catalog[n.type]?.kind !== "trigger" &&
          p.x >= n.position.x - 12 && p.x <= n.position.x + w(n) + 12 &&
          p.y >= n.position.y - 20 && p.y <= n.position.y + h(n.id) + 8,
      )
      if (target) {
        // One connection per port: a new one replaces the old.
        const edges = graph.edges
          .filter((x) => !(x.source === drag.from && x.source_port === drag.port))
          .concat({ id: newId("e"), source: drag.from, source_port: drag.port, target: target.id })
        onChange({ ...graph, edges })
      }
    }
    setDrag(null)
    setTemp(null)
  }

  const deleteSelection = () => {
    if (selection.edge) {
      onChange({ ...graph, edges: graph.edges.filter((x) => x.id !== selection.edge) })
      onSelect({ node: null, edge: null })
    } else if (selection.node) {
      const n = graph.nodes.find((x) => x.id === selection.node)
      if (!n || catalog[n.type]?.kind === "trigger") return
      onChange({
        nodes: graph.nodes.filter((x) => x.id !== n.id),
        edges: graph.edges.filter((x) => x.source !== n.id && x.target !== n.id),
      })
      onSelect({ node: null, edge: null })
    }
  }

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault()
      deleteSelection()
    }
  }

  const onDragOver = (e: React.DragEvent) => {
    if (!e.dataTransfer.types.includes(DRAG_TYPE)) return
    e.preventDefault()
    e.dataTransfer.dropEffect = "copy"
    setDropping(true)
  }

  const onDrop = (e: React.DragEvent) => {
    setDropping(false)
    const type = e.dataTransfer.getData(DRAG_TYPE)
    if (!type) return
    e.preventDefault()
    const p = toWorld(e.clientX, e.clientY)
    onDropStep(type, { x: Math.round(p.x - NODE_W / 2), y: Math.round(p.y - 40) })
  }

  const byId = new Map(graph.nodes.map((n) => [n.id, n]))
  const incoming = new Set(graph.edges.map((x) => x.target))
  const edges = graph.edges.flatMap((x) => {
    const a = byId.get(x.source), b = byId.get(x.target)
    if (!a || !b) return []
    const p = portAt(a, x.source_port)
    const q = { x: b.position.x + w(b) / 2, y: b.position.y }
    const labelled = outsOf(a).length > 1
    return [{ ...x, p, q, d: curve(p.x, p.y, q.x, q.y - ARROW_GAP - ARROW_LEN + 2), port: labelled ? portTone(x.source_port) : undefined }]
  })
  const selEdge = edges.find((x) => x.id === selection.edge)
  const linkFrom = drag?.kind === "link" ? byId.get(drag.from) : undefined
  const linkStart = linkFrom && drag?.kind === "link" ? portAt(linkFrom, drag.port) : null
  const dot = 22 * view.k

  return (
    <section
      ref={vp}
      tabIndex={0}
      aria-label="Flow canvas. Drag the background to pan, scroll to zoom, drag a dot to connect, Delete removes the selection."
      onPointerDown={onBgDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={onUp}
      onKeyDown={onKey}
      onDragOver={onDragOver}
      onDragLeave={() => setDropping(false)}
      onDrop={onDrop}
      className="relative min-w-0 flex-1 touch-none overflow-hidden rounded-[22px] bg-[var(--op-sand)] outline-none select-none focus-visible:shadow-[inset_0_0_0_2px_#E2560F]"
      style={{
        backgroundImage: "radial-gradient(circle, var(--op-line-3) 1.1px, transparent 1.4px)",
        backgroundSize: `${dot}px ${dot}px`,
        backgroundPosition: `${view.x}px ${view.y}px`,
        cursor: drag?.kind === "pan" ? "grabbing" : "grab",
      }}
    >
      <div className="absolute top-0 left-0 size-0 origin-top-left" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}>
        {edges.map((x) => {
          const on = x.id === selection.edge
          return (
            <svg key={x.id} aria-hidden="true" width="1" height="1" className="pointer-events-none absolute top-0 left-0 overflow-visible">
              <path
                d={x.d}
                fill="none"
                stroke="transparent"
                strokeWidth={18}
                className="cursor-pointer"
                style={{ pointerEvents: "stroke" }}
                onPointerDown={(e) => {
                  e.stopPropagation()
                  vp.current?.focus()
                  onSelect({ node: null, edge: x.id })
                }}
              />
              <path d={x.d} fill="none" stroke={on ? "#E2560F" : (x.port?.edge ?? "#C9B6A8")} strokeWidth={on ? 2.5 : 2} strokeDasharray={x.port?.dash} strokeLinecap="round" />
              <path d={arrowHead(x.q.x, x.q.y)} fill={on ? "#E2560F" : (x.port?.edge ?? "#C9B6A8")} stroke={on ? "#E2560F" : (x.port?.edge ?? "#C9B6A8")} strokeWidth={1.5} strokeLinejoin="round" />
            </svg>
          )
        })}

        {linkStart && temp && (
          <svg aria-hidden="true" width="1" height="1" className="pointer-events-none absolute top-0 left-0 overflow-visible">
            <path d={curve(linkStart.x, linkStart.y, temp.x, temp.y)} fill="none" stroke="#E2560F" strokeWidth={2} strokeDasharray="6 5" strokeLinecap="round" />
            <circle cx={temp.x} cy={temp.y} r={6} fill="#FFFFFF" stroke="#E2560F" strokeWidth={2} />
          </svg>
        )}

        {selEdge && (
          <button
            type="button"
            data-nodrag="1"
            onClick={deleteSelection}
            aria-label="Delete this connection"
            title="Delete connection"
            className="absolute z-[6] -mt-3.5 -ml-3.5 flex size-7 cursor-pointer items-center justify-center rounded-full border-2 border-[var(--op-sand)] bg-[#FF3B30] p-0 shadow-[0_4px_12px_rgba(255,59,48,0.3)]"
            style={{ left: (selEdge.p.x + selEdge.q.x) / 2, top: (selEdge.p.y + selEdge.q.y) / 2 }}
          >
            <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="3" strokeLinecap="round"><path d="m6 6 12 12M18 6 6 18" /></svg>
          </button>
        )}

        {graph.nodes.map((n) => {
          const on = selection.node === n.id && !selection.edge
          const trigger = catalog[n.type]?.kind === "trigger"
          const session = catalog[n.type]?.window === "session"
          return (
            <div
              key={n.id}
              data-node-id={n.id}
              ref={(el) => {
                if (!el) return
                els.current.set(n.id, el)
                observer.current?.observe(el)
                return () => {
                  observer.current?.unobserve(el)
                  els.current.delete(n.id)
                }
              }}
              onPointerDown={(e) => onNodeDown(e, n)}
              className="absolute flex cursor-grab flex-col gap-[9px] rounded-[20px] p-3.5"
              style={{ left: n.position.x, top: n.position.y, width: w(n), zIndex: on ? 4 : 2, ...nodeTone(trigger, session, on) }}
            >
              <NodeBody node={n} trigger={trigger} catalog={catalog} templates={templates} media={media} problem={problems.get(n.id)} />

              {!trigger && (
                <span
                  className="absolute top-[-7px] left-1/2 -ml-[7px] size-3.5 rounded-full bg-white"
                  style={{ boxShadow: `inset 0 0 0 2px ${incoming.has(n.id) ? "#C9B6A8" : "#E2560F"}, 0 1px 2px rgba(0,0,0,0.1)` }}
                />
              )}
              {outsOf(n).map((port, i, all) => {
                const labelled = all.length > 1 ? { ...portTone(port), label: portLabel(n, port) } : undefined
                const left = `${(100 * (i + 1)) / (all.length + 1)}%`
                return (
                  <span key={port}>
                    <button
                      type="button"
                      data-nodrag="1"
                      onPointerDown={(e) => onPortDown(e, n, port)}
                      aria-label={`Connect from ${catalog[n.type]?.label ?? n.type}${labelled ? ` (${labelled.label})` : ""}`}
                      title={PORT_HINTS[port] ?? "Drag to another step to connect"}
                      className="absolute bottom-[-9px] -ml-[9px] size-[18px] cursor-crosshair touch-none rounded-full border-[3px] border-white p-0 shadow-[0_1px_4px_rgba(20,20,20,0.25)]"
                      style={{ left, background: labelled?.dot ?? "#E2560F" }}
                    />
                    {labelled && (
                      <span
                        className="pointer-events-none absolute top-[calc(100%+13px)] -translate-x-1/2 rounded-full px-2 py-px text-[11px] font-semibold whitespace-nowrap"
                        style={{ left, background: labelled.bg, color: labelled.fg, boxShadow: `inset 0 0 0 1px ${labelled.line}` }}
                      >
                        {labelled.label}
                      </span>
                    )}
                  </span>
                )
              })}
              {on && !trigger && (
                <button
                  type="button"
                  data-nodrag="1"
                  onClick={deleteSelection}
                  aria-label="Delete this step"
                  title="Delete step"
                  className="absolute -top-[11px] -right-[11px] flex size-7 cursor-pointer items-center justify-center rounded-full border-2 border-[var(--op-sand)] bg-[#FF3B30] p-0 shadow-[0_4px_12px_rgba(255,59,48,0.3)]"
                >
                  <svg aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13" /></svg>
                </button>
              )}
            </div>
          )
        })}
      </div>

      <div data-nodrag="1" className="absolute top-3 left-3 z-[8] flex cursor-default items-center gap-3 rounded-full bg-[var(--op-card)]/95 px-3.5 py-[7px] text-xs text-[var(--op-ink-2)] shadow-[0_0_0_1px_rgba(20,20,20,0.05),0_4px_14px_rgba(20,20,20,0.06)]">
        <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-full bg-[var(--op-peach)] shadow-[inset_0_0_0_1.5px_#E2560F]" />Message · within 24h of their last message</span>
        <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-[3px] bg-[#7C2D12]" />Template · sendable anytime</span>
      </div>
      {dropping && (
        <div className="pointer-events-none absolute top-14 left-1/2 z-[8] flex -translate-x-1/2 items-center gap-2 rounded-full bg-[var(--op-peach-2)] px-3 py-1.5 text-xs font-semibold text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]">
          Drop anywhere on the canvas
        </div>
      )}
      <div role="group" aria-label="Zoom" data-nodrag="1" className="absolute bottom-3.5 left-3.5 z-[8] flex cursor-default items-center gap-0.5 rounded-full bg-[var(--op-card)] p-1 shadow-[0_0_0_1px_rgba(20,20,20,0.05),0_4px_16px_rgba(0,0,0,0.08)]">
        <button type="button" onClick={() => zoomBy(1 / 1.2)} aria-label="Zoom out" className="size-[34px] cursor-pointer rounded-full border-0 bg-transparent text-lg text-[var(--op-ink)]">−</button>
        <span className="min-w-11 text-center text-xs font-semibold tabular-nums">{Math.round(view.k * 100)}%</span>
        <button type="button" onClick={() => zoomBy(1.2)} aria-label="Zoom in" className="size-[34px] cursor-pointer rounded-full border-0 bg-transparent text-lg text-[var(--op-ink)]">+</button>
        <button type="button" onClick={fit} className="min-h-[34px] cursor-pointer rounded-full border-0 bg-[var(--op-chip)] px-3 text-xs font-semibold text-[var(--op-ink)]">Fit</button>
      </div>
      <div data-nodrag="1" className="absolute right-3.5 bottom-3.5 z-[8] flex max-w-[70%] cursor-default flex-wrap justify-end gap-2.5 rounded-full bg-[var(--op-card)]/90 px-3 py-1.5 text-[11px] text-[var(--op-ink-3)] shadow-[0_0_0_1px_rgba(20,20,20,0.05)]">
        <span>Drag to pan</span><span>Scroll to zoom</span>
        <span>Drag <span className="inline-block size-2 rounded-full bg-[#E2560F] align-middle" /> to connect</span><span>Delete removes</span>
      </div>
    </section>
  )
}

const RING = "0 0 0 3px var(--op-sand), 0 0 0 5px #E2560F, "

function nodeTone(trigger: boolean, session: boolean, on: boolean): React.CSSProperties {
  if (trigger) {
    return {
      background:
        "radial-gradient(circle at 100% 0%, rgba(255,160,100,0.45) 0%, rgba(255,160,100,0) 50%), linear-gradient(150deg, #C8470B 0%, #A8380A 55%, #7C2D12 100%)",
      color: "#FFFFFF",
      boxShadow: (on ? RING : "") + "0 10px 24px rgba(124,45,18,0.25)",
    }
  }
  return {
    background: "var(--op-card)",
    color: "var(--op-ink)",
    boxShadow: (on ? RING : "") + `inset 0 0 0 1.5px ${session ? "var(--op-peach-line)" : "#7C2D12"}, 0 10px 24px rgba(0,0,0,0.05)`,
  }
}

const FALLBACK_NOTE: Record<string, (p: SessionProps) => string> = {
  skip: () => "After 24h: skipped",
  template: (p) => `After 24h: sends ${p.fallback_template.template_name || "a template"}`,
}

/** Kicker, title and summary lines for a session message card. */
function messageSummary(node: FlowNode, catalog: Catalog, media: Map<string, Media>) {
  const label = catalog[node.type]?.label ?? node.type
  const kicker = `Send · ${label}`
  let title = label
  let bubble = ""
  const meta: string[] = []
  if (node.type === "send_text") {
    const p = node.properties as TextProps
    title = "Text message"
    bubble = p.text.length > 150 ? `${p.text.slice(0, 150)}…` : p.text
    if (p.preview_url) meta.push("Link preview")
  } else if (MEDIA_NODES[node.type]) {
    const p = node.properties as MediaProps
    const file = p.media_id ? media.get(p.media_id) : undefined
    if (p.source === "url") {
      try {
        title = p.url ? new URL(p.url).pathname.split("/").pop() || new URL(p.url).host : "Add a link"
      } catch {
        title = "Add a link"
      }
      meta.push("From a link")
    } else {
      title = file?.filename ?? (p.media_id ? "Uploaded file" : "Choose a file")
      if (file) meta.push(node.type === "send_sticker" ? `${file.animated ? "Animated" : "Static"} · ${formatSize(file.size)}` : formatSize(file.size))
    }
    if (p.voice) meta.push("Voice message")
    if (p.caption) bubble = p.caption.length > 120 ? `${p.caption.slice(0, 120)}…` : p.caption
  } else if (node.type === "send_location") {
    const p = node.properties as LocationProps
    title = p.name || (p.latitude && p.longitude ? `${p.latitude}, ${p.longitude}` : "Add a location")
    if (p.address) meta.push(p.address)
  } else if (node.type === "send_contacts") {
    const p = node.properties as ContactsProps
    const names = p.contacts.map((c) => c.name.trim()).filter(Boolean)
    title = names.length ? names.join(", ") : "Add a contact"
    if (p.contacts.length > 1) meta.push(`${p.contacts.length} contacts`)
  } else {
    ;({ title, bubble } = interactiveSummary(node, label, meta))
  }
  const s = node.properties as SessionProps
  if (s.pause) meta.push(`Then pauses ${pauseText(s.pause)}`)
  if (s.reply_to_trigger) meta.push("Quotes their message")
  const note = FALLBACK_NOTE[s.if_window_closed]?.(s)
  if (note) meta.push(note)
  return { kicker, title, bubble, meta: meta.join(" · ") }
}

const WAITS: Record<string, string> = { "30m": "30 min", "1h": "1 hour", "4h": "4 hours", "23h": "23 hours" }
const clip = (text: string, max = 150) => (text.length > max ? `${text.slice(0, max)}…` : text)

/** Title and bubble for an interactive step; adds its details to meta. */
function interactiveSummary(node: FlowNode, label: string, meta: string[]): { title: string; bubble: string } {
  const p = node.properties as Record<string, unknown> & { body?: string }
  let title = label
  if (node.type === "send_list") {
    const l = node.properties as ListProps
    meta.push(`Menu “${l.button || "…"}” · ${l.rows.length} of 10 rows`)
  } else if (node.type === "send_cta_url") {
    const c = node.properties as CtaUrlProps
    let host = ""
    try {
      host = new URL(c.url.replace(/\{\{[^}]*\}\}/g, "x")).host
    } catch {
      host = ""
    }
    meta.push(`Button “${c.label || "…"}”${host ? ` → ${host}` : ""}`)
  } else if (node.type === "send_flow") {
    const f = node.properties as FlowProps
    title = f.flow_name || (f.flow_id ? "WhatsApp Flow" : "Choose a Flow")
    meta.push(`Button “${f.cta || "…"}”${f.mode === "draft" ? " · Draft version" : ""}`)
  } else if (node.type === "send_media_carousel") {
    const m = node.properties as MediaCarouselProps
    meta.push(`${m.cards.length} cards · ${m.button_type === "url" ? "link buttons" : "quick replies"}`)
  } else if (node.type === "send_product") {
    title = (node.properties as ProductProps).product?.name || "Choose a product"
  } else if (node.type === "send_product_list") {
    const l = node.properties as ProductListProps
    const total = l.sections.reduce((a, x) => a + x.products.length, 0)
    meta.push(`${total} of 30 products in ${l.sections.length} ${l.sections.length === 1 ? "section" : "sections"}`)
  } else if (node.type === "send_catalog") {
    meta.push("Opens your catalog in the chat")
  } else if (node.type === "send_product_carousel") {
    meta.push(`${(node.properties as ProductCarouselProps).products.length} product cards`)
  } else if (node.type === "send_address_request") {
    meta.push("Delivery address form · India")
  }
  const w = node.properties as Partial<WaitingProps>
  if (w.wait_for_reply) meta.push(`Waits ${WAITS[w.reply_timeout ?? "30m"]} for a reply`)
  if (w.wait_for_reply && w.save_as) meta.push(`Saves it as {{vars.${w.save_as}}}`)
  if (node.type === "send_question") return { title: "Question", bubble: clip((node.properties as QuestionProps).text) }
  return { title, bubble: clip(p.body ?? "") }
}

const MODE_TITLE: Record<string, string> = {
  exact: "Message is a keyword",
  contains: "Message contains a keyword",
  starts: "Message starts with a keyword",
  regex: "Message matches a pattern",
}
const MODE_LABEL: Record<string, string> = { exact: "Exact", contains: "Contains", starts: "Starts with", regex: "Regex" }

function NodeBody({ node, trigger, catalog, templates, media, problem }: {
  node: FlowNode
  trigger: boolean
  catalog: Catalog
  templates: Template[]
  media: Map<string, Media>
  problem?: string
}) {
  let kicker: string, title: string, meta = "", bubble = ""
  let chips: string[] = []
  let tags: { label: string; ok: boolean }[] = []

  if (node.type === "keyword_trigger") {
    const p = node.properties as KeywordProps
    kicker = "Trigger · Keyword"
    title = MODE_TITLE[p.match_mode] ?? MODE_TITLE.contains
    chips = p.keywords.length > 6 ? [...p.keywords.slice(0, 6), `+${p.keywords.length - 6}`] : p.keywords
    meta = [MODE_LABEL[p.match_mode], p.match_mode !== "regex" && p.whole_words && "whole word", p.pause && `then pauses ${pauseText(p.pause)}`]
      .filter(Boolean).join(" · ")
  } else if (catalog[node.type]?.group === "templates") {
    const p = node.properties as TemplateProps
    const t = findTemplate(templates, p)
    kicker = t ? `Template · ${t.category.charAt(0)}${t.category.slice(1).toLowerCase()}` : `Template · ${catalog[node.type].label}`
    title = p.template_name || "Choose a template"
    if (p.template_name) {
      tags = t
        ? [{ label: t.status === "APPROVED" ? "Approved" : t.status.toLowerCase().replace("_", " "), ok: t.status === "APPROVED" }, { label: t.language, ok: true }]
        : [{ label: "Not found", ok: false }]
      if (t) meta = templateSummary(t, p)
    }
    if (p.pause) meta = [meta, `Then pauses ${pauseText(p.pause)}`].filter(Boolean).join(" · ")
  } else if (catalog[node.type]?.window === "session") {
    ;({ kicker, title, bubble, meta } = messageSummary(node, catalog, media))
  } else {
    kicker = "Step"
    title = catalog[node.type]?.label ?? node.type
  }
  const tile = tileStyle(catalog[node.type])

  return (
    <>
      <div className="flex min-w-0 items-center gap-2.5">
        <span
          className="flex size-8 flex-none items-center justify-center"
          style={trigger ? { background: "rgba(255,255,255,0.18)", borderRadius: 16 } : { background: tile.background, borderRadius: tile.radius === 15 ? 16 : 9 }}
        >
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={trigger ? "#FFFFFF" : tile.ink} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[node.type] ?? ICONS.send_template_message} /></svg>
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="text-xs font-semibold whitespace-nowrap" style={{ color: trigger ? "#FFE6D5" : "var(--op-rust)" }}>{kicker}</span>
          <span className="truncate text-sm font-semibold">{title}</span>
        </span>
      </div>
      {bubble && (
        <div className="line-clamp-3 rounded-[14px_14px_14px_4px] bg-[var(--op-chip)] px-[11px] py-2 text-xs leading-[1.45] whitespace-pre-line">{bubble}</div>
      )}
      {chips.length > 0 && (
        <div className="flex flex-wrap gap-[5px]">
          {chips.map((c, i) => (
            <span key={i} className="rounded-full bg-white/16 px-[9px] py-px text-xs font-semibold shadow-[inset_0_0_0_1px_rgba(255,230,213,0.4)]">{c}</span>
          ))}
        </div>
      )}
      {tags.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {tags.map((t) => (
            <span
              key={t.label}
              className={`rounded-md px-[7px] py-px text-[11px] font-semibold ${t.ok ? "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]" : "bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]"}`}
            >
              {t.label}
            </span>
          ))}
        </div>
      )}
      {meta && <div className="text-xs leading-snug" style={{ color: trigger ? "#FFE6D5" : "var(--op-muted)" }}>{meta}</div>}
      {problem && (
        <div className="flex items-start gap-1.5 rounded-[10px] bg-[#FFF8E6] px-2 py-[7px] text-[11px] leading-snug text-[#6B4700]">
          <svg aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#B07A00" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mt-px flex-none"><path d="M12 4 2.8 19.5h18.4zM12 10v4M12 16.8v.2" /></svg>
          <span>{problem}</span>
        </div>
      )}
    </>
  )
}
