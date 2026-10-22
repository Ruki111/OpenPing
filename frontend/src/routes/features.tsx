import { createFileRoute, Link } from "@tanstack/react-router"

import { Eyebrow, Panel, SiteLayout, SoonChip, sitePrimary } from "@/components/site"
import { CampaignsCard, ContactsCard, InboxCard, TemplatesCard } from "@/components/site-cards"

export const Route = createFileRoute("/features")({
  head: () => ({ meta: [{ title: "Features · OpenPing" }] }),
  component: Features,
})

// Everything listed here exists in the app today; planned work lives on /roadmap.
const SECTIONS = [
  {
    id: "campaigns",
    title: "Campaigns",
    lead: "Send an approved template to many people at once, and see what happened to every message.",
    points: [
      "Send to everyone in an imported file, or pick contacts by hand",
      "Fill template variables per person from contact fields or file columns",
      "Attach an image, video or document header once for the whole send",
      "Schedule for later, pause, resume or cancel while it runs",
      "Optional reminder 24 hours later to people who haven't replied",
      "Per-recipient sent, delivered, read and failed, with Meta's error reasons and CSV export",
      "Respects Meta's daily messaging limit: wait for room, or send what fits",
    ],
  },
  {
    id: "inbox",
    title: "Shared inbox",
    lead: "Every customer reply in one live list your whole team can work from.",
    points: [
      "Live updates over WebSockets, with unread counts and search",
      "Shows how long the 24-hour reply window has left",
      "Reply with text, attachments, or an approved template with a live preview",
      "Campaign messages appear inside each thread, so you have the full context",
      "Delivery and read ticks on what you send; failed sends say why",
    ],
  },
  {
    id: "contacts",
    title: "Contacts",
    lead: "One shared contact list, built from the files you already have.",
    points: [
      "Import CSV or Excel (.xlsx) files with column mapping",
      "Large files import in the background; numbers de-duplicate automatically",
      "Opt people out by hand, and STOP replies opt them out for you",
      "Marketing opt-outs made inside WhatsApp are honoured on marketing sends",
      "Search by name, number or handle; message or add to a campaign from the list",
    ],
  },
  {
    id: "templates",
    title: "Templates",
    lead: "Write WhatsApp templates without touching JSON, then keep them in sync with Meta.",
    points: [
      "Builder for header, body, footer and buttons, with a live phone preview",
      "Numbered or named variables, checked before you submit",
      "Submit for Meta review; approvals, rejections and quality updates arrive by webhook",
      "Sync imports templates you created elsewhere in your Meta account",
    ],
  },
]

const VISUAL: Record<string, React.ReactNode> = {
  campaigns: <CampaignsCard more={false} className="mt-6" />,
  inbox: <InboxCard more={false} className="mt-6" />,
  contacts: <ContactsCard more={false} className="mt-6" />,
  templates: <TemplatesCard more={false} className="mt-6" />,
}

const SOON = ["Automation flows", "Instagram DMs", "Team assignment", "Public API and SDK", "MCP server"]

function Check() {
  return (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" className="mt-[3px] flex-none">
      <path d="M20 6 9 17l-5-5" />
    </svg>
  )
}

function Features() {
  return (
    <SiteLayout>
      <Panel>
        <Eyebrow>Features</Eyebrow>
        <h1 className="op-display m-0 max-w-3xl text-[44px] leading-[1.05] font-bold tracking-[-0.03em] sm:text-[56px]">
          What OpenPing does <span className="text-[#C2410C]">today</span>
        </h1>
        <p className="m-0 mt-5 max-w-2xl text-[17px] leading-relaxed text-[#57575B]">
          Four parts that work together: campaigns to reach people, an inbox to talk to them, contacts to keep track of them, and
          templates to get your messages approved.
        </p>
        <nav aria-label="On this page" className="mt-8 flex flex-wrap gap-2">
          {SECTIONS.map((s) => (
            <a key={s.id} href={`#${s.id}`} className="rounded-full border border-[#EEEEEA] bg-white px-4 py-2 text-sm font-semibold text-[#141414] no-underline hover:border-[#C2410C]">
              {s.title}
            </a>
          ))}
        </nav>
      </Panel>

      {SECTIONS.map((s, i) => (
        <Panel key={s.id} id={s.id} tone={i % 2 ? "light" : "white"} className="grid scroll-mt-24 gap-8 lg:grid-cols-[0.8fr_1.2fr]">
          <div>
            <h2 className="op-display m-0 text-[34px] leading-tight font-bold tracking-[-0.02em]">{s.title}</h2>
            <p className="m-0 mt-3 max-w-sm text-[15px] leading-relaxed text-[#57575B]">{s.lead}</p>
            {VISUAL[s.id]}
          </div>
          <ul className="m-0 grid list-none content-start gap-3 p-0 sm:grid-cols-2">
            {s.points.map((p) => (
              <li key={p} className={`flex gap-2.5 rounded-2xl p-4 text-[15px] leading-snug ${i % 2 ? "bg-white" : "bg-[#FAFAF8]"}`}>
                <Check />
                {p}
              </li>
            ))}
          </ul>
        </Panel>
      ))}

      <Panel tone="dark" className="flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h2 className="op-display m-0 text-[32px] leading-tight font-bold tracking-[-0.02em]">On the way</h2>
          <div className="mt-4 flex flex-wrap gap-2">
            {SOON.map((x) => (
              <span key={x} className="flex items-center gap-2 rounded-full bg-white/10 px-3.5 py-2 text-sm">
                {x} <SoonChip />
              </span>
            ))}
          </div>
        </div>
        <Link to="/roadmap" className={sitePrimary}>See the roadmap</Link>
      </Panel>
    </SiteLayout>
  )
}
