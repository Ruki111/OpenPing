import { createFileRoute, Link } from "@tanstack/react-router"

import { seo } from "@/lib/seo"
import { SiteLayout, SoonChip, sitePrimary } from "@/components/site"
import { CampaignsCard, ContactsCard, Glyph, ICON, InboxCard, TemplatesCard, type IconName } from "@/components/site-cards"

export const Route = createFileRoute("/features")({
  ssr: true,
  head: () =>
    seo({
      path: "/features",
      title: "Features · WhatsApp broadcasts, inbox and contacts | OpenPing",
      description:
        "Scheduled WhatsApp template broadcasts, a live shared inbox, CSV and Excel contact imports with opt-outs, Meta template approval and delivery reports.",
    }),
  component: Features,
})

// Everything on this page exists in the app today; planned work is in the On the way strip and /roadmap.
// The small visuals in each card are drawings of the UI, never figures.

// --- tiny drawings used inside capability cards ---------------------------------------------

function Chips({ items }: { items: string[] }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      {items.map((t) => (
        <span key={t} className="rounded-full bg-[var(--op-chip)] px-2.5 py-1 text-[12px] font-semibold text-[var(--op-ink-2)]">{t}</span>
      ))}
    </span>
  )
}

function Bar() {
  return (
    <span className="flex flex-col gap-1.5">
      <span className="flex h-2.5 overflow-hidden rounded-full">
        <span className="w-[52%] bg-[#E2560F]" />
        <span className="w-[22%] bg-[#F48B4A]" />
        <span className="w-[14%] bg-[#FDBA8C]" />
        <span className="op-hatch w-[12%]" />
      </span>
      <span className="flex justify-between text-[11px] text-[var(--op-muted)]"><span>Read</span><span>Delivered</span><span>Sent</span><span>Failed</span></span>
    </span>
  )
}

function Meter() {
  return (
    <span className="flex flex-col gap-1.5">
      <span className="flex justify-between text-[11px] text-[var(--op-muted)]"><span>Used today</span><span>Room left</span></span>
      <span className="h-2 overflow-hidden rounded-full bg-[var(--op-chip)]">
        <span className="block h-full w-[64%] rounded-full bg-[#FF7638]" />
      </span>
    </span>
  )
}

function Ticks() {
  return (
    <span className="flex items-center gap-2 text-[12px] text-[var(--op-muted)]">
      <span className="rounded-[14px_14px_4px_14px] bg-[linear-gradient(150deg,#C8470B,var(--op-rust))] px-3 py-1.5 text-white">On my way!</span>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M2.5 12.5 7 17 17.5 6.5M11 15.5l1.5 1.5L23 6.5" /></svg>
      read
    </span>
  )
}

function Session() {
  return <span className="w-fit rounded-md bg-[var(--op-ok-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">Session · reply window open</span>
}

function Mapping() {
  return (
    <span className="flex flex-col gap-1.5 text-[12px]">
      {[["Full name", "name"], ["Mobile", "phone_number"]].map(([a, b]) => (
        <span key={a} className="flex items-center gap-2">
          <span className="rounded-lg bg-[var(--op-chip)] px-2 py-1 font-mono">{a}</span>
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2" strokeLinecap="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
          <span className="rounded-lg bg-[var(--op-peach-2)] px-2 py-1 font-mono text-[var(--op-rust)]">{b}</span>
        </span>
      ))}
    </span>
  )
}

function Status({ items }: { items: [string, string][] }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      {items.map(([t, tone]) => (
        <span key={t} className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${tone}`}>{t}</span>
      ))}
    </span>
  )
}

function Quality() {
  return (
    <span className="flex gap-3 text-[12px] text-[var(--op-muted)]">
      {[["#22A04B", "Green"], ["#E8A317", "Yellow"], ["#C0262D", "Red"]].map(([c, t]) => (
        <span key={t} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: c }} />{t}</span>
      ))}
    </span>
  )
}

const OK = "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]"
const WAIT = "bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]"
const NO = "bg-[var(--op-bad-bg)] text-[var(--op-bad)] shadow-[inset_0_0_0_1px_var(--op-bad-line)]"

// --- content -------------------------------------------------------------------------------------

type Cap = { icon: IconName; title: string; text: string; visual?: React.ReactNode; wide?: boolean }
type Area = { id: string; n: string; title: string; lead: string; icon: IconName; card: React.ReactNode; caps: Cap[] }

const AREAS: Area[] = [
  {
    id: "campaigns",
    n: "01",
    title: "Campaigns",
    lead: "Send an approved template to many people at once, and see what happened to every message.",
    icon: "campaigns",
    card: <CampaignsCard bare />,
    caps: [
      { icon: "users", title: "Pick your audience", text: "Everyone in an imported file, or contacts you tick by hand.", visual: <Chips items={["Imported file", "Picked contacts"]} /> },
      { icon: "braces", title: "Personal variables", text: "Fill {{1}} or {{name}} per person from contact fields or file columns." },
      { icon: "clip", title: "Media headers", text: "Attach an image, video or document once for the whole send." },
      { icon: "clock", title: "Full control", text: "Schedule for later, then pause, resume or cancel while it runs.", visual: <Chips items={["Schedule", "Pause", "Resume", "Cancel"]} /> },
      { icon: "chart", title: "Per-recipient reports", text: "Every person's status with Meta's own error reasons, and CSV export.", visual: <Bar />, wide: true },
      { icon: "bell", title: "Follow-up reminders", text: "Optionally message anyone who hasn't replied 24 hours later." },
      { icon: "gauge", title: "Daily limit aware", text: "Wait for room under Meta's limit, or send to as many as fit.", visual: <Meter /> },
    ],
  },
  {
    id: "inbox",
    n: "02",
    title: "Shared inbox",
    lead: "Every customer reply in one live list your whole team can work from.",
    icon: "inbox",
    card: <InboxCard bare />,
    caps: [
      { icon: "bolt", title: "Live, not refreshed", text: "New messages and status changes stream in over WebSockets." },
      { icon: "timer", title: "Reply window", text: "See how long you can still reply freely before a template is needed.", visual: <Session /> },
      { icon: "reply", title: "Reply your way", text: "Text, attachments, quotes, or an approved template with a live preview.", wide: true, visual: <Chips items={["Text", "Image", "Document", "Template"]} /> },
      { icon: "layers", title: "Full context", text: "Campaign messages sit inside each thread, next to the replies." },
      { icon: "check", title: "Delivery ticks", text: "Sent, delivered and read on what you send; failed sends say why.", visual: <Ticks /> },
    ],
  },
  {
    id: "contacts",
    n: "03",
    title: "Contacts",
    lead: "One shared contact list, built from the files you already have.",
    icon: "contacts",
    card: <ContactsCard bare />,
    caps: [
      { icon: "upload", title: "CSV and Excel imports", text: "Map your columns to contact fields; big files import in the background.", visual: <Mapping />, wide: true },
      { icon: "merge", title: "No duplicates", text: "The same phone number always resolves to one contact." },
      { icon: "stop", title: "Consent handled", text: "STOP replies and manual opt-outs are skipped on every send.", visual: <Status items={[["Subscribed", OK], ["Opted out", NO]]} /> },
      { icon: "search", title: "Find and act", text: "Search by name or number, then message them or add them to a campaign." },
      { icon: "bell", title: "WhatsApp opt-outs", text: "People who stop marketing inside WhatsApp are left out of marketing sends." },
    ],
  },
  {
    id: "templates",
    n: "04",
    title: "Templates",
    lead: "Write WhatsApp templates without touching JSON, then keep them in sync with Meta.",
    icon: "templates",
    card: <TemplatesCard bare />,
    caps: [
      { icon: "phone", title: "Live phone preview", text: "Build header, body, footer and buttons and see the message as it will arrive." },
      { icon: "braces", title: "Checked variables", text: "Numbered or named placeholders, validated before you submit." },
      { icon: "check", title: "Meta review", text: "Submit in one click; approvals, rejections and quality arrive on their own.", visual: <Status items={[["Approved", OK], ["In review", WAIT], ["Rejected", NO]]} />, wide: true },
      { icon: "sync", title: "Two-way sync", text: "Import templates you made elsewhere in your Meta account." },
      { icon: "gauge", title: "Quality ratings", text: "Meta's quality rating for each template, so you spot problems early.", visual: <Quality /> },
    ],
  },
]

const SOON: { icon: IconName; title: string }[] = [
  { icon: "flow", title: "Automation flows" },
  { icon: "camera", title: "Instagram DMs" },
  { icon: "users", title: "Team assignment" },
  { icon: "code", title: "Public API and SDK" },
  { icon: "mcp", title: "MCP server" },
]

// --- page ----------------------------------------------------------------------------------------

function JumpTile({ area, i }: { area: Area; i: number }) {
  const tone = i === 0 ? "op-flame" : i === 3 ? "op-ember" : "border border-[var(--op-line)] bg-[var(--op-card)]"
  const dark = i === 0 || i === 3
  return (
    <a href={`#${area.id}`} className={`group flex min-h-[132px] flex-col justify-between gap-4 rounded-[24px] p-4 sm:min-h-[150px] sm:p-5 no-underline ${tone} ${dark ? "text-white" : "text-[var(--op-ink)]"}`}>
      <span className="flex items-center justify-between">
        <Glyph d={ICON[area.icon]} tone={i === 3 ? "dark" : i === 0 ? "white" : "peach"} size={38} />
        <span className={`flex size-9 items-center justify-center rounded-full transition-transform group-hover:translate-y-0.5 ${dark ? "bg-[var(--op-card)]" : "border border-[var(--op-line-3)]"}`}>
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke={dark ? "var(--op-rust-2)" : "var(--op-ink)"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14M6 13l6 6 6-6" /></svg>
        </span>
      </span>
      <span>
        <span className={`block text-[12px] font-semibold ${dark ? "text-[#FFD2B0]" : "text-[#C2410C]"}`}>{area.n}</span>
        <span className="op-display text-[18px] leading-tight font-semibold tracking-[-0.02em] sm:text-[22px]">{area.title}</span>
      </span>
    </a>
  )
}

function CapCard({ cap }: { cap: Cap }) {
  return (
    <div className={`flex flex-col gap-3 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] p-5 ${cap.wide ? "sm:col-span-2" : ""}`}>
      <Glyph d={ICON[cap.icon]} size={36} />
      <div>
        <h3 className="m-0 text-[16px] font-semibold">{cap.title}</h3>
        <p className="m-0 mt-1 text-[14px] leading-relaxed text-[var(--op-muted)]">{cap.text}</p>
      </div>
      {cap.visual && <div className="mt-auto pt-1">{cap.visual}</div>}
    </div>
  )
}

function AreaSection({ area, flip }: { area: Area; flip: boolean }) {
  return (
    <section id={area.id} aria-labelledby={`${area.id}-title`} className="grid scroll-mt-24 gap-3 lg:grid-cols-12">
      <div className={`flex flex-col gap-3 lg:col-span-5 ${flip ? "lg:order-2" : ""}`}>
        <div className="flex flex-col gap-3 rounded-[24px] bg-[var(--op-panel)] p-6 sm:p-7">
          <span className="flex items-center gap-3">
            <Glyph d={ICON[area.icon]} tone="dark" size={42} />
            <span className="text-[13px] font-semibold text-[#C2410C]">{area.n}</span>
          </span>
          <h2 id={`${area.id}-title`} className="op-display m-0 text-[34px] leading-tight font-bold tracking-[-0.025em]">{area.title}</h2>
          <p className="m-0 text-[15px] leading-relaxed text-[var(--op-ink-3)]">{area.lead}</p>
        </div>
        {area.card}
      </div>
      <div className="grid content-start gap-3 sm:grid-cols-2 lg:col-span-7">
        {area.caps.map((c) => <CapCard key={c.title} cap={c} />)}
      </div>
    </section>
  )
}

function Features() {
  return (
    <SiteLayout>
      <section className="grid gap-3 lg:grid-cols-12">
        <div className="flex flex-col justify-between gap-8 rounded-[24px] bg-[var(--op-panel)] p-6 sm:p-10 lg:col-span-6">
          <span className="w-fit rounded-2xl bg-[var(--op-card)] px-3 py-1.5 text-[12px] font-semibold text-[var(--op-ink-3)] shadow-[0_0_0_1px_var(--op-line)] sm:rounded-full">Features · all shipping today</span>
          <div>
            <h1 className="op-display m-0 text-[40px] leading-[1.04] font-bold tracking-[-0.035em] text-balance min-[400px]:text-[46px] sm:text-[58px]">
              Four tools, <span className="text-[#C2410C]">one WhatsApp loop.</span>
            </h1>
            <p className="m-0 mt-5 max-w-lg text-[17px] leading-relaxed text-[var(--op-ink-3)]">
              Campaigns to reach people, an inbox to talk to them, contacts to keep track of them, and templates to get your messages
              approved.
            </p>
          </div>
          <Link to="/developers" className={`${sitePrimary} w-full sm:w-fit`}>Self-host OpenPing</Link>
        </div>
        <nav aria-label="Jump to a feature" className="grid grid-cols-2 gap-3 lg:col-span-6">
          {AREAS.map((a, i) => <JumpTile key={a.id} area={a} i={i} />)}
        </nav>
      </section>

      {AREAS.map((a, i) => <AreaSection key={a.id} area={a} flip={i % 2 === 1} />)}

      <section aria-labelledby="soon-title" className="op-ember flex flex-col gap-6 rounded-[24px] p-6 sm:p-10">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <span className="w-fit"><SoonChip /></span>
            <h2 id="soon-title" className="op-display m-0 mt-3 text-[30px] leading-tight font-bold tracking-[-0.02em] sm:text-[36px]">On the way</h2>
          </div>
          <Link to="/roadmap" className={`${sitePrimary} w-full sm:w-fit`}>See the roadmap</Link>
        </div>
        <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 min-[420px]:grid-cols-2 lg:grid-cols-5">
          {SOON.map((s) => (
            <li key={s.title} className="flex items-center gap-3 rounded-[20px] bg-white/8 p-4 shadow-[inset_0_0_0_1px_rgba(255,255,255,0.08)]">
              <Glyph d={ICON[s.icon]} tone="dark" size={36} />
              <span className="text-[14px] font-semibold">{s.title}</span>
            </li>
          ))}
        </ul>
      </section>
    </SiteLayout>
  )
}
