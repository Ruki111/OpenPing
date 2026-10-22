import { createFileRoute } from "@tanstack/react-router"

export const Route = createFileRoute("/dashboard/automation/")({ component: Automation })

// ponytail: placeholder until the flows backend exists; the flow builder design is in the ref files.
function Automation() {
  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <header>
        <h1 className="op-display m-0 text-[34px] leading-tight font-bold">Automation</h1>
        <div className="mt-1.5 text-[15px] text-[var(--op-muted)]">Flows that reply, qualify and hand over for you.</div>
      </header>
      <section className="op-soon flex min-h-[320px] flex-col items-center justify-center gap-3 rounded-[22px] p-10 text-center">
        <span className="rounded-md bg-[var(--op-peach)] px-2 py-0.5 text-xs font-semibold text-[var(--op-rust)]">Coming soon</span>
        <h2 className="op-display m-0 text-2xl font-semibold tracking-[-0.03em] text-[var(--op-rust-2)]">The flow builder is on its way</h2>
        <p className="m-0 max-w-md text-sm text-[var(--op-muted)]">
          Keyword triggers, list and button replies, delays and hand-over to your team. Until then, use Campaigns for
          bulk sends and the Inbox for replies.
        </p>
      </section>
    </div>
  )
}
