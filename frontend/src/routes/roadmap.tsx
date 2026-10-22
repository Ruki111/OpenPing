import { createFileRoute, Link } from "@tanstack/react-router"

import { Eyebrow, Panel, SiteLayout, SoonChip, sitePrimary } from "@/components/site"

export const Route = createFileRoute("/roadmap")({
  head: () => ({ meta: [{ title: "Roadmap · OpenPing" }] }),
  component: Roadmap,
})

// Shipped = in the app now. Next = planned, no dates promised.
const SHIPPED = [
  ["Campaigns", "Template sends to files or picked contacts, scheduling, pause/resume, reminders and per-recipient reports"],
  ["Shared inbox", "Live conversations, reply window, text, attachments and template replies"],
  ["Contacts", "CSV and Excel imports, de-duplication, opt-outs and WhatsApp marketing opt-outs"],
  ["Templates", "No-code builder with preview, Meta review and sync"],
  ["Accounts", "Cookie sessions, roles and email verification"],
]

const NEXT = [
  ["Automation flows", "Keyword triggers, list and button replies, delays and hand-over to a person"],
  ["Instagram DMs", "Instagram conversations alongside WhatsApp in the same inbox"],
  ["Team assignment", "Assign and resolve conversations and see who is handling what"],
  ["Public API and SDK", "A documented API and typed SDK for syncing contacts and triggering sends"],
  ["MCP server", "Let AI agents work your inbox and campaigns"],
  ["Contact insights", "Tags, notes, order history and growth over time"],
]

function Item({ title, text, done }: { title: string; text: string; done: boolean }) {
  return (
    <li className="flex gap-3.5 rounded-[22px] border border-[#EEEEEA] bg-white p-5">
      <span className={`mt-0.5 flex size-7 flex-none items-center justify-center rounded-full ${done ? "bg-[#EEF8F1]" : "op-hatch"}`}>
        {done && (
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#16692E" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M20 6 9 17l-5-5" /></svg>
        )}
      </span>
      <div>
        <h3 className="m-0 flex flex-wrap items-center gap-2 text-base font-semibold">
          {title}
          {!done && <SoonChip />}
        </h3>
        <p className="m-0 mt-1 text-sm leading-relaxed text-[#57575B]">{text}</p>
      </div>
    </li>
  )
}

function Roadmap() {
  return (
    <SiteLayout>
      <Panel>
        <Eyebrow>Roadmap</Eyebrow>
        <h1 className="op-display m-0 max-w-3xl text-[44px] leading-[1.05] font-bold tracking-[-0.03em] sm:text-[56px]">
          What's shipped, and <span className="text-[#C2410C]">what's next</span>
        </h1>
        <p className="m-0 mt-5 max-w-2xl text-[17px] leading-relaxed text-[#57575B]">
          If it's under Shipped, it's in the app today. Everything under Next is planned but not built yet, so we don't put dates on it.
        </p>
      </Panel>

      <div className="grid gap-3 lg:grid-cols-2">
        <Panel tone="light" className="py-10 sm:py-12">
          <h2 className="op-display m-0 text-[28px] font-bold tracking-[-0.02em]">Shipped</h2>
          <ul className="m-0 mt-6 flex list-none flex-col gap-3 p-0">
            {SHIPPED.map(([t, x]) => <Item key={t} title={t} text={x} done />)}
          </ul>
        </Panel>
        <Panel tone="light" className="py-10 sm:py-12">
          <h2 className="op-display m-0 text-[28px] font-bold tracking-[-0.02em]">Next</h2>
          <ul className="m-0 mt-6 flex list-none flex-col gap-3 p-0">
            {NEXT.map(([t, x]) => <Item key={t} title={t} text={x} done={false} />)}
          </ul>
        </Panel>
      </div>

      <Panel tone="dark" className="flex flex-col items-start gap-5 sm:flex-row sm:items-center sm:justify-between">
        <h2 className="op-display m-0 text-[30px] leading-tight font-bold tracking-[-0.02em]">Use what's shipped today.</h2>
        <Link to="/developers" className={sitePrimary}>Self-host OpenPing</Link>
      </Panel>
    </SiteLayout>
  )
}
