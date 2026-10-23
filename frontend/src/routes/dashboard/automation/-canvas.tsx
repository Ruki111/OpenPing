// The flow canvas: pan (drag background), zoom (scroll), move steps, drag a port onto a step to
// connect, click a connection to select it, Delete removes the selection. Ported from the design.
import { useCallback, useEffect, useRef, useState } from "react"

import {
  ICONS,
  NODE_W,
  newId,
  type Catalog,
  type FlowNode,
  type Graph,
  type KeywordProps,
  type Template,
  type TemplateProps,
} from "./-flow"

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

export function Canvas({ graph, catalog, templates, problems, selection, onSelect, onChange, onDropStep }: Props) {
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
  const outsOf = (n: FlowNode) => catalog[n.type]?.outputs ?? ["out"]
  const portAt = (n: FlowNode, port: string) => {
    const outs = outsOf(n)
    const i = Math.max(0, outs.indexOf(port))
    return { x: n.position.x + (NODE_W * (i + 1)) / (outs.length + 1), y: n.position.y + h(n.id) }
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
    const x1 = Math.max(...xs) + NODE_W
    const y1 = Math.max(...graph.nodes.map((n) => n.position.y + (heights[n.id] ?? FALLBACK_H)))
    const pad = 80
    const k = clamp(Math.min((el.clientWidth - pad * 2) / (x1 - x0), (el.clientHeight - pad * 2) / (y1 - y0)), 0.3, 1)
    setView({ k, x: (el.clientWidth - (x1 - x0) * k) / 2 - x0 * k, y: Math.max(pad, (el.clientHeight - (y1 - y0) * k) / 2) - y0 * k })
  }, [graph.nodes, heights])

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
          p.x >= n.position.x - 12 && p.x <= n.position.x + NODE_W + 12 &&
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
    const q = { x: b.position.x + NODE_W / 2, y: b.position.y }
    return [{ ...x, p, q, d: curve(p.x, p.y, q.x, q.y) }]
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
              <path d={x.d} fill="none" stroke={on ? "#E2560F" : "#C9B6A8"} strokeWidth={on ? 2.5 : 2} strokeLinecap="round" />
              <circle cx={x.q.x} cy={x.q.y} r={4} fill={on ? "#E2560F" : "#C9B6A8"} />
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
              style={{ left: n.position.x, top: n.position.y, width: NODE_W, zIndex: on ? 4 : 2, ...nodeTone(trigger, on) }}
            >
              <NodeBody node={n} trigger={trigger} catalog={catalog} templates={templates} problem={problems.get(n.id)} />

              {!trigger && (
                <span
                  className="absolute top-[-7px] left-1/2 -ml-[7px] size-3.5 rounded-full bg-white"
                  style={{ boxShadow: `inset 0 0 0 2px ${incoming.has(n.id) ? "#C9B6A8" : "#E2560F"}, 0 1px 2px rgba(0,0,0,0.1)` }}
                />
              )}
              {outsOf(n).map((port, i, all) => (
                <button
                  key={port}
                  type="button"
                  data-nodrag="1"
                  onPointerDown={(e) => onPortDown(e, n, port)}
                  aria-label={`Connect from ${catalog[n.type]?.label ?? n.type}`}
                  title="Drag to another step to connect"
                  className="absolute bottom-[-9px] -ml-[9px] size-[18px] cursor-crosshair touch-none rounded-full border-[3px] border-white bg-[#E2560F] p-0 shadow-[0_1px_4px_rgba(20,20,20,0.25)]"
                  style={{ left: `${(100 * (i + 1)) / (all.length + 1)}%` }}
                />
              ))}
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

function nodeTone(trigger: boolean, on: boolean): React.CSSProperties {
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
    boxShadow: (on ? RING : "") + "inset 0 0 0 1.5px #7C2D12, 0 10px 24px rgba(0,0,0,0.05)",
  }
}

const MODE_TITLE: Record<string, string> = {
  exact: "Message is a keyword",
  contains: "Message contains a keyword",
  starts: "Message starts with a keyword",
  regex: "Message matches a pattern",
}
const MODE_LABEL: Record<string, string> = { exact: "Exact", contains: "Contains", starts: "Starts with", regex: "Regex" }

function NodeBody({ node, trigger, catalog, templates, problem }: {
  node: FlowNode
  trigger: boolean
  catalog: Catalog
  templates: Template[]
  problem?: string
}) {
  let kicker: string, title: string, meta = ""
  let chips: string[] = []
  let tags: { label: string; ok: boolean }[] = []

  if (node.type === "keyword_trigger") {
    const p = node.properties as KeywordProps
    kicker = "Trigger · Keyword"
    title = MODE_TITLE[p.match_mode] ?? MODE_TITLE.contains
    chips = p.keywords.length > 6 ? [...p.keywords.slice(0, 6), `+${p.keywords.length - 6}`] : p.keywords
    meta = [MODE_LABEL[p.match_mode], p.match_mode !== "regex" && p.whole_words && "whole word"].filter(Boolean).join(" · ")
  } else if (node.type === "send_template_message") {
    const p = node.properties as TemplateProps
    const t = templates.find((x) => x.name === p.template_name && x.language === p.language_code)
    kicker = t ? `Template · ${t.category.charAt(0)}${t.category.slice(1).toLowerCase()}` : "Template"
    title = p.template_name || "Choose a template"
    if (p.template_name) {
      tags = t
        ? [{ label: t.status === "APPROVED" ? "Approved" : t.status.toLowerCase().replace("_", " "), ok: t.status === "APPROVED" }, { label: t.language, ok: true }]
        : [{ label: "Not found", ok: false }]
    }
  } else {
    kicker = "Step"
    title = catalog[node.type]?.label ?? node.type
  }

  return (
    <>
      <div className="flex min-w-0 items-center gap-2.5">
        <span
          className="flex size-8 flex-none items-center justify-center"
          style={trigger ? { background: "rgba(255,255,255,0.18)", borderRadius: 16 } : { background: "#7C2D12", borderRadius: 9 }}
        >
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[node.type] ?? ICONS.send_template_message} /></svg>
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="text-xs font-semibold whitespace-nowrap" style={{ color: trigger ? "#FFE6D5" : "#9A3412" }}>{kicker}</span>
          <span className="truncate text-sm font-semibold">{title}</span>
        </span>
      </div>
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
