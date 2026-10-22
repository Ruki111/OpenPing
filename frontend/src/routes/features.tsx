import { createFileRoute, Link } from "@tanstack/react-router"

import { SiteLayout, SoonChip, sitePrimary } from "@/components/site"
import { CampaignsCard, ContactsCard, InboxCard, TemplatesCard } from "@/components/site-cards"

export const Route = createFileRoute("/features")({
  head: () => ({ meta: [{ title: "Features · OpenPing" }] }),
  component: Features,
})

// Everything on this page exists in the app today; planned work is in the On the way strip and /roadmap.
// The small visuals in each card are drawings of the UI, never figures.

const ICON = {
  campaigns: "M4 10.5v3A1.5 1.5 0 0 0 5.5 15H8l7 4V5L8 9H5.5A1.5 1.5 0 0 0 4 10.5zM18.5 9.5a3.5 3.5 0 0 1 0 5",
  inbox: "M6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-1A2.5 2.5 0 0 1 4 14.5v-8A2.5 2.5 0 0 1 6.5 4zM8.5 9.5h7M8.5 12.5h4",
  contacts: "M9.5 5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM3.5 19.5c.8-3.2 3.2-5 6-5s5.2 1.8 6 5M16 5.5a3 3 0 0 1 0 6M17.5 14.8c1.7.6 2.7 2.2 3 4.7",
  templates: "M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4",
  users: "M9.5 5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM3.5 19.5c.8-3.2 3.2-5 6-5s5.2 1.8 6 5",
  braces: "M8 4c-2 0-2.5 1-2.5 3v2c0 1.5-.8 2.5-2 3 1.2.5 2 1.5 2 3v2c0 2 .5 3 2.5 3M16 4c2 0 2.5 1 2.5 3v2c0 1.5.8 2.5 2 3-1.2.5-2 1.5-2 3v2c0 2-.5 3-2.5 3",
  clip: "m19.5 11.5-7.6 7.6a4.6 4.6 0 0 1-6.5-6.5L13 5a3 3 0 0 1 4.3 4.3l-7.6 7.5a1.5 1.5 0 0 1-2.1-2.1l7-7",
  clock: "M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM12 8v4l2.5 2.5",
  bell: "M6.5 10a5.5 5.5 0 0 1 11 0c0 5.5 2 7 2 7h-15s2-1.5 2-7zM10 20a2.2 2.2 0 0 0 4 0",
  chart: "M5 19V9M10 19V5M15 19v-7M20 19v-4",
  gauge: "M4 16a8 8 0 0 1 16 0M12 16l3.5-4",
  bolt: "M13 2 4 14h7l-1 8 9-12h-7z",
  timer: "M12 7a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13zM12 10.5v3M9.5 3.5h5",
  reply: "M9 7 4 12l5 5M4 12h10a6 6 0 0 1 6 6",
  layers: "M3 7.5 12 3l9 4.5L12 12zM3 12l9 4.5 9-4.5M3 16.5 12 21l9-4.5",
  check: "M4.5 12.5 9 17l10.5-10.5",
  upload: "M12 16V4M7 9l5-5 5 5M5 20h14",
  merge: "M7 4v6a5 5 0 0 0 5 5h5M14 12l3 3-3 3M7 20v-4",
  stop: "M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM6.5 6.5l11 11",
  search: "M11 4.5a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13zM20 20l-4-4",
  phone: "M8 3h8a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM11 18h2",
  sync: "M4 12a8 8 0 0 1 14-5.3M20 4v4h-4M20 12a8 8 0 0 1-14 5.3M4 20v-4h4",
  flow: "M5.5 3.5h2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM16.5 14.5h2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM6.5 9.5v2a3 3 0 0 0 3 3h5",
  camera: "M4 8a2 2 0 0 1 2-2h2l1.5-2h5L16 6h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM12 9.5a3 3 0 1 1 0 6 3 3 0 0 1 0-6z",
  code: "m8.5 8-4 4 4 4M15.5 8l4 4-4 4M13.5 5.5l-3 13",
  mcp: "M9 3.5v4M15 3.5v4M6.5 7.5h11v3a5.5 5.5 0 0 1-11 0zM12 16v4.5",
}
type IconName = keyof typeof ICON

function Glyph({ d, tone = "peach", size = 40 }: { d: string; tone?: "peach" | "dark" | "white"; size?: number }) {
  const bg = tone === "dark" ? "bg-[#141414]" : tone === "white" ? "bg-white" : "bg-[#FFE6D5]"
  const stroke = tone === "dark" ? "#FFB27A" : "#C2410C"
  return (
    <span className={`flex flex-none items-center justify-center rounded-2xl ${bg}`} style={{ width: size, height: size }}>
      <svg aria-hidden="true" width={size / 2} height={size / 2} viewBox="0 0 24 24" fill="none" stroke={stroke} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>
    </span>
  )
}

// --- tiny drawings used inside capability cards ---------------------------------------------

function Chips({ items }: { items: string[] }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      {items.map((t) => (
        <span key={t} className="rounded-full bg-[#F4F4F2] px-2.5 py-1 text-[12px] font-semibold text-[#3A3A3C]">{t}</span>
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
      <span className="flex justify-between text-[11px] text-[#6E6E73]"><span>Read</span><span>Delivered</span><span>Sent</span><span>Failed</span></span>
    </span>
  )
}

function Meter() {
  return (
    <span className="flex flex-col gap-1.5">
      <span className="flex justify-between text-[11px] text-[#6E6E73]"><span>Used today</span><span>Room left</span></span>
      <span className="h-2 overflow-hidden rounded-full bg-[#F4F4F2]">
        <span className="block h-full w-[64%] rounded-full bg-[#FF7638]" />
      </span>
    </span>
  )
}

function Ticks() {
  return (
    <span className="flex items-center gap-2 text-[12px] text-[#6E6E73]">
      <span className="rounded-[14px_14px_4px_14px] bg-[linear-gradient(150deg,#C8470B,#9A3412)] px-3 py-1.5 text-white">On my way!</span>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M2.5 12.5 7 17 17.5 6.5M11 15.5l1.5 1.5L23 6.5" /></svg>
      read
    </span>
  )
}

function Session() {
  return <span className="w-fit rounded-md bg-[#EEF8F1] px-2 py-0.5 text-[11px] font-semibold text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]">Session · reply window open</span>
}

function Mapping() {
  return (
    <span className="flex flex-col gap-1.5 text-[12px]">
      {[["Full name", "name"], ["Mobile", "phone_number"]].map(([a, b]) => (
        <span key={a} className="flex items-center gap-2">
          <span className="rounded-lg bg-[#F4F4F2] px-2 py-1 font-mono">{a}</span>
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2" strokeLinecap="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
          <span className="rounded-lg bg-[#FFF5EE] px-2 py-1 font-mono text-[#9A3412]">{b}</span>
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
    <span className="flex gap-3 text-[12px] text-[#6E6E73]">
      {[["#22A04B", "Green"], ["#E8A317", "Yellow"], ["#C0262D", "Red"]].map(([c, t]) => (
        <span key={t} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: c }} />{t}</span>
      ))}
    </span>
  )
}

const OK = "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]"
const WAIT = "bg-[#FFF8E6] text-[#8A5A00] shadow-[inset_0_0_0_1px_#F3DFAE]"
const NO = "bg-[#FDF0F0] text-[#A12A2A] shadow-[inset_0_0_0_1px_#F2CFCF]"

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
  const tone = i === 0 ? "op-flame" : i === 3 ? "op-ember" : "border border-[#EEEEEA] bg-white"
  const dark = i === 0 || i === 3
  return (
    <a href={`#${area.id}`} className={`group flex min-h-[132px] flex-col justify-between gap-4 rounded-[24px] p-4 sm:min-h-[150px] sm:p-5 no-underline ${tone} ${dark ? "text-white" : "text-[#141414]"}`}>
      <span className="flex items-center justify-between">
        <Glyph d={ICON[area.icon]} tone={i === 3 ? "dark" : i === 0 ? "white" : "peach"} size={38} />
        <span className={`flex size-9 items-center justify-center rounded-full transition-transform group-hover:translate-y-0.5 ${dark ? "bg-white" : "border border-[#DADAD6]"}`}>
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke={dark ? "#7C2D12" : "#141414"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14M6 13l6 6 6-6" /></svg>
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
    <div className={`flex flex-col gap-3 rounded-[22px] border border-[#EEEEEA] bg-white p-5 ${cap.wide ? "sm:col-span-2" : ""}`}>
      <Glyph d={ICON[cap.icon]} size={36} />
      <div>
        <h3 className="m-0 text-[16px] font-semibold">{cap.title}</h3>
        <p className="m-0 mt-1 text-[14px] leading-relaxed text-[#6E6E73]">{cap.text}</p>
      </div>
      {cap.visual && <div className="mt-auto pt-1">{cap.visual}</div>}
    </div>
  )
}

function AreaSection({ area, flip }: { area: Area; flip: boolean }) {
  return (
    <section id={area.id} aria-labelledby={`${area.id}-title`} className="grid scroll-mt-24 gap-3 lg:grid-cols-12">
      <div className={`flex flex-col gap-3 lg:col-span-5 ${flip ? "lg:order-2" : ""}`}>
        <div className="flex flex-col gap-3 rounded-[24px] bg-[#FAFAF8] p-6 sm:p-7">
          <span className="flex items-center gap-3">
            <Glyph d={ICON[area.icon]} tone="dark" size={42} />
            <span className="text-[13px] font-semibold text-[#C2410C]">{area.n}</span>
          </span>
          <h2 id={`${area.id}-title`} className="op-display m-0 text-[34px] leading-tight font-bold tracking-[-0.025em]">{area.title}</h2>
          <p className="m-0 text-[15px] leading-relaxed text-[#57575B]">{area.lead}</p>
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
        <div className="flex flex-col justify-between gap-8 rounded-[24px] bg-[#FAFAF8] p-6 sm:p-10 lg:col-span-6">
          <span className="w-fit rounded-2xl bg-white px-3 py-1.5 text-[12px] font-semibold text-[#57575B] shadow-[0_0_0_1px_#EEEEEA] sm:rounded-full">Features · all shipping today</span>
          <div>
            <h1 className="op-display m-0 text-[40px] leading-[1.04] font-bold tracking-[-0.035em] text-balance min-[400px]:text-[46px] sm:text-[58px]">
              Four tools, <span className="text-[#C2410C]">one WhatsApp loop.</span>
            </h1>
            <p className="m-0 mt-5 max-w-lg text-[17px] leading-relaxed text-[#57575B]">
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
