import { createFileRoute, Link } from "@tanstack/react-router"
import { useEffect, useMemo, useState } from "react"
import { toast } from "sonner"

import { Canvas, DRAG_TYPE, type Selection } from "./-canvas"
import { ICONS, api, localProblems, newId, type Catalog, type Flow, type Graph, type Template } from "./-flow"
import { Inspector, Switch } from "./-inspector"

export const Route = createFileRoute("/dashboard/automation/$id")({ component: FlowBuilder })

const pill = "flex min-h-9 cursor-pointer items-center gap-2 rounded-full border-0 px-3 text-[13px] font-semibold"

function FlowBuilder() {
  const { id } = Route.useParams()
  const [flow, setFlow] = useState<Flow | null>(null)
  const [catalog, setCatalog] = useState<Catalog>({})
  const [templates, setTemplates] = useState<Template[]>([])
  const [graph, setGraph] = useState<Graph>({ nodes: [], edges: [] })
  const [name, setName] = useState("")
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState("")
  const [selection, setSelection] = useState<Selection>({ node: null, edge: null })

  useEffect(() => {
    let cancelled = false
    Promise.all([
      api<Flow>(`/flows/${id}`),
      api<Catalog>("/flows/node-catalog"),
      // Without a WhatsApp connection there are no templates; the builder still opens.
      api<{ templates: Template[] }>("/templates?status=APPROVED&limit=200").catch(() => ({ templates: [] })),
    ])
      .then(([f, c, t]) => {
        if (cancelled) return
        setFlow(f)
        setGraph(f.graph)
        setName(f.name)
        setCatalog(c)
        setTemplates(t.templates)
      })
      .catch((e) => !cancelled && setLoadError(e instanceof Error ? e.message : "Could not load the flow"))
    return () => {
      cancelled = true
    }
  }, [id])

  // Losing unsaved edits to a tab close is easy; ask first.
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [dirty])

  const problems = useMemo(() => localProblems(graph, catalog), [graph, catalog])
  const node = graph.nodes.find((n) => n.id === selection.node) ?? null

  const edit = (next: Graph) => {
    setGraph(next)
    setDirty(true)
  }

  const addStep = (type: string, at?: { x: number; y: number }) => {
    const entry = catalog[type]
    if (!entry || entry.kind === "trigger") return
    const lowest = graph.nodes.reduce((a, n) => (n.position.y > a.position.y ? n : a), graph.nodes[0])
    const position = at ?? { x: lowest?.position.x ?? 0, y: (lowest?.position.y ?? 0) + 200 }
    const step = { id: newId("step"), type, position, properties: structuredClone(entry.defaults) }
    edit({ ...graph, nodes: [...graph.nodes, step] })
    setSelection({ node: step.id, edge: null })
  }

  const save = async (patch: Record<string, unknown>, done: string) => {
    setBusy(true)
    try {
      const next = await api<Flow>(`/flows/${id}`, { method: "PATCH", body: JSON.stringify(patch) })
      setFlow(next)
      if ("graph" in patch) setDirty(false)
      toast.success(done)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not save the flow")
    } finally {
      setBusy(false)
    }
  }

  const saveDraft = () => save({ name: name.trim() || "Untitled flow", graph }, "Flow saved")

  const toggleLive = () => {
    if (flow?.status === "live") return save({ status: "draft" }, "Flow switched off")
    if (problems.size) {
      setSelection({ node: null, edge: null })
      toast.error("Finish the steps marked in orange before going live")
      return
    }
    // Going live saves the canvas too, so what runs is what you see.
    return save({ name: name.trim() || "Untitled flow", graph, status: "live" }, "Flow is live")
  }

  if (loadError) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 p-10 text-center">
        <p className="m-0 text-[15px] text-[var(--op-muted)]">{loadError}</p>
        <Link to="/dashboard/automation" className="text-sm font-semibold text-[var(--op-rust)]">Back to flows</Link>
      </div>
    )
  }
  if (!flow) return <div className="flex flex-1 items-center justify-center text-sm text-[var(--op-muted)]">Loading flow…</div>

  const live = flow.status === "live"
  const steps = graph.nodes.filter((n) => catalog[n.type]?.kind !== "trigger").length
  const actions = Object.entries(catalog).filter(([, c]) => c.kind === "action")
  const triggers = Object.entries(catalog).filter(([, c]) => c.kind === "trigger")

  return (
    <div className="flex flex-1 flex-col gap-3 p-3">
      <header className="flex flex-wrap items-center justify-between gap-2.5 rounded-[20px] px-2.5 py-2">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <Link
            to="/dashboard/automation"
            aria-label="Back to all flows"
            className="flex size-9 flex-none items-center justify-center rounded-full bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.06),0_0_0_1px_rgba(20,20,20,0.05)]"
          >
            <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="m14.5 6-6 6 6 6" /></svg>
          </Link>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <label>
                <span className="sr-only">Flow name</span>
                <input
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value)
                    setDirty(true)
                  }}
                  maxLength={120}
                  className="op-display w-[min(320px,60vw)] rounded-lg border-0 bg-transparent px-1 text-xl font-semibold tracking-[-0.03em] text-[var(--op-ink)] outline-none hover:bg-[var(--op-field)] focus:bg-[var(--op-field)]"
                />
              </label>
              {live ? (
                <span className="flex items-center gap-[5px] rounded-md bg-[var(--op-ok-bg)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">
                  <span className="size-1.5 rounded-full bg-[#22A04B]" />Live
                </span>
              ) : (
                <span className="rounded-md bg-[var(--op-chip)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-ink-3)]">Draft</span>
              )}
              {dirty && (
                <span className="rounded-md bg-[var(--op-peach-2)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]">Unsaved changes</span>
              )}
            </div>
            <div className="mt-0.5 px-1 text-xs text-[var(--op-muted)]">Flow · 1 trigger · {steps} {steps === 1 ? "step" : "steps"}</div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {problems.size > 0 && (
            <button
              type="button"
              onClick={() => setSelection({ node: null, edge: null })}
              className={`${pill} bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]`}
            >
              <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M12 4 2.8 19.5h18.4zM12 10v4M12 16.8v.2" /></svg>
              {problems.size} to finish
            </button>
          )}
          <button
            type="button"
            role="switch"
            aria-checked={live}
            disabled={busy}
            onClick={toggleLive}
            className={`${pill} bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_1px_2px_rgba(20,20,20,0.06),0_0_0_1px_rgba(20,20,20,0.05)] disabled:opacity-60`}
          >
            <Switch on={live} />
            {live ? "Live" : "Off"}
          </button>
          <button
            type="button"
            onClick={saveDraft}
            disabled={busy || !dirty}
            className="min-h-9 cursor-pointer rounded-full border-0 bg-[#C2410C] px-[18px] text-[13px] font-semibold text-white shadow-[0_1px_2px_rgba(124,45,18,0.2)] disabled:cursor-default disabled:opacity-50"
          >
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      </header>

      <div className="flex h-[calc(100dvh-190px)] min-h-[560px] gap-3 rounded-3xl">
        <aside aria-label="Steps library" className="flex w-[220px] flex-none flex-col gap-0.5 overflow-y-auto rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-2.5 py-3.5">
          <div className="op-display px-2 pt-0.5 pb-2.5 text-base font-semibold tracking-[-0.02em]">Steps</div>
          <PaletteGroup title="Triggers">
            {triggers.map(([type, c]) => (
              <PaletteItem key={type} type={type} label={c.label} tag="In use" hint="A flow has exactly one trigger" disabled />
            ))}
          </PaletteGroup>
          <PaletteGroup title="Templates">
            {actions.map(([type, c]) => (
              <PaletteItem key={type} type={type} label={c.label} hint="Drag onto the canvas, or click to add" onAdd={() => addStep(type)} />
            ))}
          </PaletteGroup>
          <p className="m-0 px-2 pt-3 text-xs leading-relaxed text-[var(--op-muted)]">Text, lists, buttons, delays and hand-over are coming next.</p>
        </aside>

        <Canvas
          graph={graph}
          catalog={catalog}
          templates={templates}
          problems={problems}
          selection={selection}
          onSelect={setSelection}
          onChange={edit}
          onDropStep={addStep}
        />

        <Inspector
          node={node}
          catalog={catalog}
          templates={templates}
          problems={problems}
          onChange={(properties) => node && edit({ ...graph, nodes: graph.nodes.map((n) => (n.id === node.id ? { ...n, properties } : n)) })}
          onDelete={() => {
            if (!node) return
            edit({ nodes: graph.nodes.filter((n) => n.id !== node.id), edges: graph.edges.filter((e) => e.source !== node.id && e.target !== node.id) })
            setSelection({ node: null, edge: null })
          }}
        />
      </div>
    </div>
  )
}

function PaletteGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <>
      <div className="mt-1 flex min-h-8 items-center px-2 text-[13px] font-semibold text-[var(--op-ink-2)]">{title}</div>
      {children}
    </>
  )
}

function PaletteItem({ type, label, tag, hint, disabled, onAdd }: {
  type: string
  label: string
  tag?: string
  hint: string
  disabled?: boolean
  onAdd?: () => void
}) {
  const trigger = type === "keyword_trigger"
  return (
    <button
      type="button"
      draggable={!disabled}
      onDragStart={(e) => {
        e.dataTransfer.setData(DRAG_TYPE, type)
        e.dataTransfer.effectAllowed = "copy"
      }}
      onClick={onAdd}
      disabled={disabled}
      title={hint}
      className="flex min-h-10 cursor-grab items-center gap-2.5 rounded-xl border-0 bg-transparent px-2 text-left text-[13px] font-medium text-[var(--op-ink)] hover:bg-[var(--op-chip)] disabled:cursor-default disabled:hover:bg-transparent"
    >
      <span className="flex size-[30px] flex-none items-center justify-center" style={{ borderRadius: trigger ? 15 : 9, background: trigger ? "#C2410C" : "#7C2D12" }}>
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[type] ?? ICONS.send_template_message} /></svg>
      </span>
      <span className="flex-1">{label}</span>
      {tag && <span className="rounded-[5px] bg-[var(--op-chip)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--op-muted)]">{tag}</span>}
    </button>
  )
}
