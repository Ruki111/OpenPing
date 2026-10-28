import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { PageHeader, PlusDisc, card, confirmAction, primaryBtn } from "@/components/op"
import { api, starterGraph, type Catalog, type Flow, type KeywordProps } from "./-flow"

export const Route = createFileRoute("/dashboard/automation/")({ component: Automation })

const th = "border-y border-[var(--op-line-2)] px-3 py-2.5 text-left font-medium"
const td = "border-b border-[var(--op-chip)] px-3 py-3"

function Automation() {
  const navigate = useNavigate()
  const [flows, setFlows] = useState<Flow[] | null>(null)
  const [loadError, setLoadError] = useState("")
  const [creating, setCreating] = useState(false)

  useEffect(() => {
    api<Flow[]>("/flows")
      .then(setFlows)
      .catch((e) => setLoadError(e instanceof Error ? e.message : "Could not load flows"))
  }, [])

  const create = async () => {
    setCreating(true)
    try {
      const catalog = await api<Catalog>("/flows/node-catalog")
      const flow = await api<Flow>("/flows", { method: "POST", body: JSON.stringify({ name: "Untitled flow", graph: starterGraph(catalog) }) })
      navigate({ to: "/dashboard/automation/$id", params: { id: String(flow.id) } })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not create the flow")
      setCreating(false)
    }
  }

  const remove = async (flow: Flow) => {
    if (!(await confirmAction(`Delete “${flow.name}”?`, "Contacts already in it finish their current step.", "Delete flow"))) return
    try {
      await api(`/flows/${flow.id}`, { method: "DELETE" })
      setFlows((all) => all?.filter((f) => f.id !== flow.id) ?? null)
      toast.success("Flow deleted")
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not delete the flow")
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader title="Automation" subtitle="Flows that reply, qualify and hand over for you.">
        <button type="button" onClick={create} disabled={creating} className={primaryBtn}>
          <PlusDisc />
          {creating ? "Creating…" : "New flow"}
        </button>
      </PageHeader>

      {loadError && <p className="m-0 text-sm text-[var(--op-bad)]">{loadError}</p>}

      {flows?.length === 0 && (
        <section className="op-soon flex min-h-[320px] flex-col items-center justify-center gap-3 rounded-[22px] p-10 text-center">
          <h2 className="op-display m-0 text-2xl font-semibold tracking-[-0.03em] text-[var(--op-rust-2)]">Reply to keywords automatically</h2>
          <p className="m-0 max-w-md text-sm text-[var(--op-muted)]">
            Start a flow when someone messages a keyword like “pricing”, and answer with an approved template, any time of day.
          </p>
          <button type="button" onClick={create} disabled={creating} className={`${primaryBtn} mt-2`}>
            <PlusDisc />
            Create your first flow
          </button>
        </section>
      )}

      {!!flows?.length && (
        <section className={`${card} overflow-x-auto p-2`}>
          <table className="w-full border-collapse text-sm">
            <thead className="text-xs text-[var(--op-muted)]">
              <tr>
                <th className={th}>Flow</th>
                <th className={th}>Keywords</th>
                <th className={th}>Status</th>
                <th className={th}>Updated</th>
                <th className={th}><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {flows.map((f) => {
                const trigger = f.graph.nodes.find((n) => n.type === "keyword_trigger")
                const keywords = (trigger?.properties as KeywordProps | undefined)?.keywords ?? []
                const steps = f.graph.nodes.length - 1
                return (
                  <tr key={f.id} className="hover:bg-[var(--op-panel-2)]">
                    <td className={td}>
                      <Link to="/dashboard/automation/$id" params={{ id: String(f.id) }} className="font-semibold text-[var(--op-ink)] no-underline hover:underline">
                        {f.name}
                      </Link>
                      <div className="text-xs text-[var(--op-muted)]">{steps} {steps === 1 ? "step" : "steps"}</div>
                    </td>
                    <td className={td}>
                      <div className="flex flex-wrap gap-1">
                        {keywords.slice(0, 4).map((k) => (
                          <span key={k} className="rounded-full bg-[var(--op-peach-2)] px-2 py-px text-xs font-semibold text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line-2)]">{k}</span>
                        ))}
                        {keywords.length > 4 && <span className="text-xs text-[var(--op-muted)]">+{keywords.length - 4}</span>}
                        {!keywords.length && <span className="text-xs text-[var(--op-muted)]">None yet</span>}
                      </div>
                    </td>
                    <td className={td}>
                      {f.status === "live" ? (
                        <span className="inline-flex items-center gap-[5px] rounded-md bg-[var(--op-ok-bg)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">
                          <span className="size-1.5 rounded-full bg-[#22A04B]" />Live
                        </span>
                      ) : f.problems.length ? (
                        <span className="rounded-md bg-[var(--op-warn-bg)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">Draft · {f.problems.length} to finish</span>
                      ) : (
                        <span className="rounded-md bg-[var(--op-chip)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-ink-3)]">Draft · ready</span>
                      )}
                    </td>
                    <td className={`${td} text-[var(--op-muted)]`}>{new Date(f.updated_at).toLocaleString()}</td>
                    <td className={`${td} text-right`}>
                      <button type="button" onClick={() => remove(f)} className="cursor-pointer rounded-full border-0 bg-transparent px-3 py-1.5 text-xs font-semibold text-[var(--op-bad)] hover:bg-[var(--op-bad-bg)]">
                        Delete
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </section>
      )}
    </div>
  )
}
