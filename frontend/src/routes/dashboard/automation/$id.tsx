import { allTemplates } from "@/lib/all-templates"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"

import { Canvas, DRAG_TYPE, type Selection } from "./-canvas"
import {
  ICONS,
  MEDIA_NODES,
  api,
  checkGraph,
  newId,
  portsOf,
  tileStyle,
  type Catalog,
  type CatalogEntry,
  type Flow,
  type Graph,
  type Media,
  type MediaProps,
  type Template,
  NEW_FLOW,
  starterGraph,
} from "./-flow"
import { Inspector, Switch } from "./-inspector"
import { TEMPLATE_STEPS } from "./-template-steps"
import { Variables, variableScope } from "./-variables"

export const Route = createFileRoute("/dashboard/automation/$id")({ component: FlowBuilder })

const pill = "flex min-h-9 cursor-pointer items-center gap-2 rounded-full border-0 px-3 text-[13px] font-semibold"

function FlowBuilder() {
  const { id } = Route.useParams()
  const navigate = useNavigate()
  const isNew = id === NEW_FLOW
  const [flow, setFlow] = useState<Flow | null>(null)
  const [catalog, setCatalog] = useState<Catalog>({})
  const [templates, setTemplates] = useState<Template[]>([])
  const [graph, setGraph] = useState<Graph>({ nodes: [], edges: [] })
  const [name, setName] = useState("")
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState("")
  const [selection, setSelection] = useState<Selection>({ node: null, edge: null })
  // Flow media library files seen so far, by id: cards and checks show their names and types.
  const [media, setMedia] = useState<Map<string, Media>>(new Map())
  const rememberMedia = (files: Media[]) =>
    setMedia((prev) => {
      const next = new Map(prev)
      for (const f of files) next.set(f.id, f)
      return next
    })

  useEffect(() => {
    let cancelled = false
    Promise.all([
      id === NEW_FLOW ? null : api<Flow>(`/flows/${id}`),
      api<Catalog>("/flows/node-catalog"),
      // Without a WhatsApp connection there are no templates; the builder still opens.
      allTemplates<Template>("APPROVED").catch((): Template[] => []),
    ])
      .then(([loaded, c, t]) => {
        if (cancelled) return
        // Nothing exists on the server yet: this is what the first save creates.
        const f: Flow = loaded ?? { id, name: "Untitled flow", status: "draft", graph: starterGraph(c), problems: [], updated_at: "" }
        setFlow(f)
        setGraph(f.graph)
        setName(f.name)
        setCatalog(c)
        setTemplates(t)
        const kinds = new Set(
          f.graph.nodes.filter((n) => MEDIA_NODES[n.type] && (n.properties as MediaProps).media_id).map((n) => MEDIA_NODES[n.type]),
        )
        for (const kind of kinds) {
          api<Media[]>(`/flows/media?kind=${kind}`).then((files) => !cancelled && rememberMedia(files)).catch(() => {})
        }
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

  // What still blocks going live, checked by the API as you edit (debounced). Media is a
  // dependency so a newly uploaded file's checks rerun.
  const [problems, setProblems] = useState<Map<string, string>>(new Map())
  useEffect(() => {
    if (!graph.nodes.length) return
    let cancelled = false
    const timer = setTimeout(() => {
      checkGraph(graph).then((found) => !cancelled && setProblems(found))
    }, 350)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [graph, media])
  const node = graph.nodes.find((n) => n.id === selection.node) ?? null

  const edit = (next: Graph) => {
    setGraph(next)
    setDirty(true)
  }

  const addStep = (type: string, at?: { x: number; y: number }) => {
    const entry = catalog[type]
    if (!entry || entry.kind === "trigger") return
    const lowest = graph.nodes.reduce((a, n) => (n.position.y > a.position.y ? n : a), graph.nodes[0])
    // Far enough below the lowest card to clear its port labels.
    const position = at ?? { x: lowest?.position.x ?? 0, y: (lowest?.position.y ?? 0) + 260 }
    const step = { id: newId("step"), type, position, properties: structuredClone(entry.defaults) }
    edit({ ...graph, nodes: [...graph.nodes, step] })
    setSelection({ node: step.id, edge: null })
  }

  const save = async (patch: Record<string, unknown>, done: string) => {
    setBusy(true)
    try {
      if (isNew) {
        const { status, ...fields } = patch
        const made = await api<Flow>("/flows", { method: "POST", body: JSON.stringify(fields) })
        setDirty(false)
        try {
          // Created as a draft first, so a refused go-live still leaves the work saved.
          if (status) await api(`/flows/${made.id}`, { method: "PATCH", body: JSON.stringify({ status }) })
        } finally {
          navigate({ to: "/dashboard/automation/$id", params: { id: made.id }, replace: true })
        }
        toast.success(done)
        return
      }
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

  const saveDraft = async () => {
    const fields = { name: name.trim() || "Untitled flow", graph }
    // People save and forget to switch it on, so offer it. Closing the dialog still saves.
    if (flow?.status !== "live" && !problems.size && await confirmAction(
      "Turn this flow on?",
      "Your flow is saved either way. While it's off it won't reply to anyone; turn it on to start answering customers.",
      "Save and go live",
      { cancel: "Just save" },
    )) return save({ ...fields, status: "live" }, "Flow is live")
    return save(fields, "Flow saved")
  }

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
  const group = (g: CatalogEntry["group"]) => Object.entries(catalog).filter(([, c]) => c.group === g)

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
              {/* Click-to-rename title: a pencil and a dashed underline show it is editable. The hidden
                  copy of the text sizes the field to the name (field-sizing isn't in every browser). */}
              <label title="Rename flow" className="group flex min-w-0 cursor-text items-center gap-1.5 rounded-lg px-1.5 py-0.5 hover:bg-[var(--op-field)] focus-within:bg-[var(--op-field)] focus-within:shadow-[inset_0_0_0_1.5px_#E2560F]">
                <span className="sr-only">Flow name</span>
                <span className="op-display grid min-w-0 max-w-[min(420px,55vw)] text-xl font-semibold tracking-[-0.03em]">
                  <span aria-hidden="true" className="invisible col-start-1 row-start-1 overflow-hidden whitespace-pre">{name || "Untitled flow"}</span>
                  <input
                    value={name}
                    placeholder="Untitled flow"
                    onChange={(e) => {
                      setName(e.target.value)
                      setDirty(true)
                    }}
                    onFocus={(e) => e.target.select()}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === "Escape") e.currentTarget.blur()
                    }}
                    maxLength={120}
                    className="col-start-1 row-start-1 w-full min-w-0 border-0 border-b border-dashed border-[var(--op-muted)]/50 bg-transparent p-0 text-[var(--op-ink)] outline-none placeholder:text-[var(--op-muted)] group-hover:border-transparent focus:border-transparent"
                  />
                </span>
                <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" className="flex-none text-[var(--op-muted)] group-hover:text-[var(--op-ink)] group-focus-within:hidden">
                  <path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
                </svg>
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
            <div className="mt-0.5 px-1.5 text-xs text-[var(--op-muted)]">Flow · 1 trigger · {steps} {steps === 1 ? "step" : "steps"}</div>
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
            disabled={busy || (!dirty && !isNew)}
            className="min-h-9 cursor-pointer rounded-full border-0 bg-[#C2410C] px-[18px] text-[13px] font-semibold text-white shadow-[0_1px_2px_rgba(124,45,18,0.2)] disabled:cursor-default disabled:opacity-50"
          >
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      </header>

      <div className="flex h-[calc(100dvh-190px)] min-h-[560px] gap-3 rounded-3xl">
        <aside aria-label="Steps library" className="flex w-[220px] flex-none flex-col gap-0.5 overflow-y-auto rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-2.5 py-3.5">
          <div className="op-display px-2 pt-0.5 pb-2.5 text-base font-semibold tracking-[-0.02em]">Steps</div>
          <PaletteGroup title="Triggers" count={group("triggers").length}>
            {group("triggers").map(([type, c]) => (
              <PaletteItem key={type} type={type} entry={c} tag="In use" hint="A flow has exactly one trigger" disabled />
            ))}
          </PaletteGroup>
          <PaletteGroup title="Messages" count={group("messages").length}>
            {group("messages").map(([type, c]) => (
              <PaletteItem
                key={type}
                type={type}
                entry={c}
                tag={c.tag}
                hint={`${MESSAGE_HINTS[type] ?? c.label}. Sends only within 24 hours of the contact's last message. Drag onto the canvas, or click to add`}
                onAdd={() => addStep(type)}
              />
            ))}
          </PaletteGroup>
          <PaletteGroup title="Interactive" count={group("interactive").length}>
            {group("interactive").map(([type, c]) => (
              <PaletteItem
                key={type}
                type={type}
                entry={c}
                tag={c.tag}
                hint={`${MESSAGE_HINTS[type] ?? c.label}. ${TAG_HINTS[c.tag] ?? ""} Drag onto the canvas, or click to add`}
                onAdd={() => addStep(type)}
              />
            ))}
          </PaletteGroup>
          <PaletteGroup title="Templates" count={group("templates").length}>
            {group("templates").map(([type, c]) => (
              <PaletteItem
                key={type}
                type={type}
                entry={c}
                tag={c.tag}
                hint={`${TEMPLATE_STEPS[type]?.hint ?? c.label}. An approved template, sendable anytime. Drag onto the canvas, or click to add`}
                onAdd={() => addStep(type)}
              />
            ))}
          </PaletteGroup>
          <p className="m-0 px-2 pt-3 text-xs leading-relaxed text-[var(--op-muted)]">Delays, conditions and hand-over are coming next.</p>
        </aside>

        <Canvas
          graph={graph}
          catalog={catalog}
          templates={templates}
          problems={problems}
          media={media}
          selection={selection}
          onSelect={setSelection}
          onChange={edit}
          onDropStep={addStep}
        />

        <Variables.Provider value={variableScope(graph, node, catalog)}>
          <Inspector
            node={node}
            catalog={catalog}
            templates={templates}
            problems={problems}
            media={media}
            onMedia={rememberMedia}
            onChange={(properties) => {
              if (!node) return
              const changed = { ...node, properties }
              // A removed button or row, or waiting switched off, takes its connections with it.
              const ports = new Set(portsOf(changed, catalog))
              edit({
                nodes: graph.nodes.map((n) => (n.id === node.id ? changed : n)),
                edges: graph.edges.filter((e) => e.source !== node.id || ports.has(e.source_port)),
              })
            }}
            onDelete={() => {
              if (!node) return
              edit({ nodes: graph.nodes.filter((n) => n.id !== node.id), edges: graph.edges.filter((e) => e.source !== node.id && e.target !== node.id) })
              setSelection({ node: null, edge: null })
            }}
          />
        </Variables.Provider>
      </div>
    </div>
  )
}

const MESSAGE_HINTS: Record<string, string> = {
  send_text: "Up to 4,096 characters, with formatting and a link preview",
  send_image: "JPEG or PNG, up to 5 MB, with a caption",
  send_video: "MP4 or 3GP, up to 16 MB, with a caption",
  send_audio: "An audio file or voice message, up to 16 MB",
  send_document: "PDF, Office or TXT, up to 100 MB",
  send_sticker: "A 512 × 512 WebP sticker",
  send_location: "A map pin with a name and address",
  send_contacts: "One or more contact cards",
  send_question: "Ask anything and wait for their reply",
  send_buttons: "Up to 3 tappable buttons",
  send_list: "A menu of up to 10 options",
  send_cta_url: "One button that opens a link",
  send_location_request: "Ask the customer to share their location",
  send_flow: "A multi-screen form inside WhatsApp",
  send_media_carousel: "2 to 10 swipeable image or video cards",
  send_product: "One product from your catalog",
  send_product_list: "Up to 30 products in sections",
  send_catalog: "Opens your whole catalog in the chat",
  send_product_carousel: "2 to 10 swipeable product cards",
  send_address_request: "A delivery address form",
}

const TAG_HINTS: Record<string, string> = {
  "24h": "Sends only within 24 hours of the contact's last message.",
  Catalog: "Needs a Meta catalog connected to this WhatsApp account. Sends within 24 hours of the contact's last message.",
  India: "Only for businesses in India messaging Indian numbers. Sends within 24 hours of the contact's last message.",
}

function PaletteGroup({ title, count, children }: { title: string; count: number; children: React.ReactNode }) {
  const [open, setOpen] = useState(true)
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="mt-1 flex min-h-8 cursor-pointer items-center gap-1.5 border-0 bg-transparent px-2 text-left text-[13px] font-semibold text-[var(--op-ink-2)]"
      >
        <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" className="transition-transform" style={{ transform: open ? "rotate(90deg)" : "none" }}><path d="m9 6 6 6-6 6" /></svg>
        <span className="flex-1">{title}</span>
        <span className="font-medium">{count}</span>
      </button>
      {open && children}
    </>
  )
}

function PaletteItem({ type, entry, tag, hint, disabled, onAdd }: {
  type: string
  entry: CatalogEntry
  tag?: string
  hint: string
  disabled?: boolean
  onAdd?: () => void
}) {
  const tile = tileStyle(entry)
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
      <span className="flex size-[30px] flex-none items-center justify-center" style={{ borderRadius: tile.radius, background: tile.background }}>
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={tile.ink} strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[type] ?? ICONS.send_template_message} /></svg>
      </span>
      <span className="flex-1">{entry.label}</span>
      {tag === "24h" ? (
        <span className="rounded-[5px] bg-[var(--op-peach-2)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--op-rust)]">24h</span>
      ) : (
        tag && <span className="rounded-[5px] bg-[var(--op-chip)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--op-muted)]">{tag}</span>
      )}
    </button>
  )
}
