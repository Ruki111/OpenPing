import { Link } from "@tanstack/react-router"

import { Avatar } from "@/components/op"

// Bento cards for the public site, drawn like the dashboard's own cards. They illustrate what each
// feature looks like, so they carry shapes and labels only, never made-up numbers.

const card = "rounded-[24px] border border-[var(--op-line)] bg-[var(--op-card)] p-5 sm:p-6"
const h3 = "op-display m-0 text-[22px] font-semibold tracking-[-0.02em]"
const sub = "m-0 mt-1.5 text-[14px] leading-relaxed text-[var(--op-muted)]"

function More({ hash, light }: { hash: string; light?: boolean }) {
  if (hash === "") return null
  return (
    <Link
      to="/features"
      hash={hash}
      aria-label={`More about ${hash}`}
      className={`flex size-9 flex-none items-center justify-center rounded-full ${light ? "bg-[var(--op-card)]" : "border border-[var(--op-line-3)]"}`}
    >
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={light ? "var(--op-rust-2)" : "var(--op-ink)"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M7 17 17 7M8 7h9v9" /></svg>
    </Link>
  )
}

// Same pill bars as the Overview chart: solid for sent days, striped for scheduled.
const WEEK = [
  { h: 46, tone: "op-hatch" },
  { h: 70, tone: "bg-[var(--op-peach)]" },
  { h: 58, tone: "bg-[#FDBA8C]" },
  { h: 92, tone: "bg-[var(--op-card)]" },
  { h: 76, tone: "bg-[#F48B4A]" },
  { h: 84, tone: "op-hatch" },
  { h: 60, tone: "op-hatch" },
]

export function CampaignsCard({ more = true, bare = false, className = "" }: { more?: boolean; bare?: boolean; className?: string }) {
  return (
    <div className={`op-flame flex flex-col gap-5 rounded-[24px] p-5 sm:p-6 ${className}`}>
      {!bare && (
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className={h3}>Campaigns</h3>
            <p className="m-0 mt-1.5 text-[14px] leading-relaxed text-[var(--op-peach)]">Send approved templates to thousands, now or on a schedule.</p>
          </div>
          <More hash={more ? "campaigns" : ""} light />
        </div>
      )}
      <div aria-hidden="true" className="flex min-h-48 flex-1 gap-2 sm:gap-3">
        {WEEK.map((d, i) => (
          <div key={i} className="flex flex-1 flex-col items-center gap-2">
            <div className="flex w-full flex-1 items-end justify-center">
              <div className={`w-full max-w-[44px] rounded-full ${d.tone}`} style={{ height: `${d.h}%` }} />
            </div>
            <span className="text-[12px] text-[var(--op-peach)]">{"SMTWTFS"[i]}</span>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-2 text-[12px] font-semibold">
        {["Schedule", "Pause & resume", "Reminders", "Per-recipient reports"].map((t) => (
          <span key={t} className="rounded-full border border-white/35 px-2.5 py-1">{t}</span>
        ))}
      </div>
    </div>
  )
}

export function InboxCard({ more = true, bare = false, className = "" }: { more?: boolean; bare?: boolean; className?: string }) {
  return (
    <div className={`${card} flex flex-col gap-4 ${className}`}>
      {!bare && (
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className={h3}>Shared inbox</h3>
            <p className={sub}>Every reply, live, for the whole team.</p>
          </div>
          <More hash={more ? "inbox" : ""} />
        </div>
      )}
      <div aria-hidden="true" className="flex flex-1 flex-col gap-2.5 rounded-[20px] bg-[var(--op-panel-2)] p-4 text-[13px] leading-snug shadow-[inset_0_0_0_1px_var(--op-line-2)]">
        <div className="flex items-center gap-2.5 pb-1">
          <Avatar name="Inbox customer" size={32} />
          <span className="h-2 w-24 min-w-0 shrink rounded-full bg-[var(--op-solid)]" />
          <span className="ml-auto flex-none rounded-md bg-[var(--op-ok-bg)] px-1.5 py-px text-[10px] font-semibold whitespace-nowrap text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">Session open</span>
        </div>
        <span className="self-center rounded-full border border-[var(--op-line)] bg-[var(--op-card)] px-2.5 py-0.5 text-[10px] font-semibold text-[var(--op-ink-3)]">Today</span>
        <p className="m-0 max-w-[78%] self-start rounded-[18px_18px_18px_6px] bg-[var(--op-bubble)] px-3 py-2">Hi! Is the offer still on?</p>
        <p className="m-0 max-w-[78%] self-end rounded-[18px_18px_6px_18px] bg-[linear-gradient(150deg,#C8470B,var(--op-rust))] px-3 py-2 text-white">Yes, until Sunday. Want the link?</p>
        <div className="mt-auto flex items-center gap-2 rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] py-1 pr-1 pl-3.5">
          <span className="flex-1 text-[12px] text-[var(--op-muted-2)]">Write a reply…</span>
          <span className="flex size-7 items-center justify-center rounded-full bg-[#C2410C]">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="var(--op-card)"><path d="M3.5 11.2 20 4l-6.6 16.3-2.6-6.9z" /></svg>
          </span>
        </div>
      </div>
    </div>
  )
}

export function ContactsCard({ more = true, bare = false, className = "" }: { more?: boolean; bare?: boolean; className?: string }) {
  const rows = [
    { seed: "Contact one", w: "w-24", chip: "Subscribed", tone: "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]" },
    { seed: "Contact two", w: "w-20", chip: "Subscribed", tone: "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]" },
    { seed: "Contact six", w: "w-28", chip: "Opted out", tone: "bg-[var(--op-bad-bg)] text-[var(--op-bad)] shadow-[inset_0_0_0_1px_var(--op-bad-line)]" },
    { seed: "Contact ten", w: "w-16", chip: "Subscribed", tone: "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]" },
  ]
  return (
    <div className={`${card} flex flex-col gap-4 ${className}`}>
      {!bare && (
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className={h3}>Contacts</h3>
            <p className={sub}>Import CSV or Excel. Opt-outs handled for you.</p>
          </div>
          <More hash={more ? "contacts" : ""} />
        </div>
      )}
      <ul aria-hidden="true" className="m-0 flex list-none flex-col p-0">
        {rows.map((r) => (
          <li key={r.seed} className="flex items-center gap-3 border-b border-[var(--op-chip)] py-2 last:border-b-0">
            <Avatar name={r.seed} size={34} />
            <span className={`h-2 rounded-full bg-[var(--op-solid)] ${r.w}`} />
            <span className={`ml-auto rounded-md px-2 py-0.5 text-[10px] font-semibold ${r.tone}`}>{r.chip}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export function DeliveryCard({ className = "" }: { className?: string }) {
  return (
    <div className={`${card} flex flex-col gap-3 ${className}`}>
      <h3 className={h3}>Delivery you can trust</h3>
      <p className={`${sub} mt-0`}>Sent, delivered, read and failed, from Meta's own webhooks.</p>
      <svg aria-hidden="true" viewBox="0 0 240 132" className="mx-auto mt-auto w-full max-w-[220px]">
        <defs>
          <pattern id="homeHatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="var(--op-peach-2)" />
            <rect width="2" height="6" fill="#E9B48F" />
          </pattern>
        </defs>
        <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="#E2560F" strokeWidth="34" strokeDasharray="200 400" />
        <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="#7C2D12" strokeWidth="34" strokeDasharray="60 400" strokeDashoffset="-205" />
        <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="url(#homeHatch)" strokeWidth="34" strokeDasharray="32 400" strokeDashoffset="-270" />
      </svg>
      <div className="flex justify-between text-[12px] text-[var(--op-ink-2)]">
        <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-full bg-[#E2560F]" />Read</span>
        <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-full bg-[#7C2D12]" />Unread</span>
        <span className="flex items-center gap-1.5"><span className="op-hatch size-2.5 rounded-full" />Failed</span>
      </div>
    </div>
  )
}

export function TemplatesCard({ more = true, bare = false, className = "" }: { more?: boolean; bare?: boolean; className?: string }) {
  return (
    <div className={`${card} flex flex-col gap-4 ${className}`}>
      {!bare && (
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className={h3}>Templates</h3>
            <p className={sub}>Build, preview, and get approved by Meta.</p>
          </div>
          <More hash={more ? "templates" : ""} />
        </div>
      )}
      <div aria-hidden="true" className="rounded-[20px] bg-[var(--op-sand)] p-3">
        <div className="overflow-hidden rounded-[14px_14px_14px_4px] bg-[var(--op-card)] text-[13px] leading-[1.45] text-[var(--op-ink-2)] shadow-[0_1px_1px_rgba(20,20,20,0.06)]">
          <div className="px-3 py-2.5">
            <b className="mb-1 block font-semibold text-[var(--op-ink)]">Order <Chip>{"{{1}}"}</Chip> shipped</b>
            Hi <Chip>{"{{2}}"}</Chip>, your order is on its way and should arrive by <Chip>{"{{3}}"}</Chip>.
          </div>
          <span className="block border-t border-[var(--op-line-2)] py-1.5 text-center text-[12px] font-semibold text-[#C2410C]">Track order</span>
        </div>
      </div>
      <span className="w-fit rounded-md bg-[var(--op-ok-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">APPROVED</span>
    </div>
  )
}

function Chip({ children }: { children: string }) {
  return <span className="rounded bg-[var(--op-peach)] px-1 font-mono text-[11px] text-[var(--op-rust)]">{children}</span>
}

export function SelfHostCard({ className = "" }: { className?: string }) {
  return (
    <div className={`op-ember flex flex-col gap-4 rounded-[24px] p-5 sm:p-6 ${className}`}>
      <div className="flex items-center justify-between">
        <h3 className={h3}>Yours to run</h3>
        <span className="rounded-md border border-[rgba(255,178,122,0.4)] px-[7px] py-0.5 text-[11px] font-semibold text-[#FFB27A]">Apache 2.0</span>
      </div>
      <p className="m-0 text-[14px] leading-relaxed text-[#D6CCC6]">Your server, your databases, your WhatsApp number on Meta's official Cloud API.</p>
      <pre className="m-0 mt-auto overflow-x-auto font-mono text-[13px] leading-relaxed text-[#F5F0EC]">
        <span className="text-[#FF9F5A]">$ </span>docker compose up -d{"\n"}
        <span className="text-[#8A7F78]"># open localhost:3000</span>
      </pre>
      <Link to="/developers" className="flex min-h-11 items-center justify-center rounded-full bg-[#C2410C] text-sm font-semibold text-white no-underline">Setup guide</Link>
    </div>
  )
}

export function StepsCard({ className = "" }: { className?: string }) {
  const steps = ["Connect your number", "Import contacts", "Get templates approved", "Send and reply"]
  return (
    <div className={`${card} flex flex-col gap-4 ${className}`}>
      <h3 className={h3}>Live in four steps</h3>
      <ol className="m-0 flex list-none flex-col gap-2 p-0">
        {steps.map((s, i) => (
          <li key={s} className="flex items-center gap-3 rounded-2xl bg-[var(--op-panel)] px-3 py-2.5 text-[14px] font-semibold">
            <span className={`flex size-7 flex-none items-center justify-center rounded-full text-[12px] text-white ${i === 3 ? "bg-[#C2410C]" : "bg-[var(--op-solid)]"}`}>{i + 1}</span>
            {s}
          </li>
        ))}
      </ol>
    </div>
  )
}


// Icons shared by the public pages (24px stroke paths) and the rounded tile they sit in.
export const ICON = {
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
  terminal: "M4.5 5h15A1.5 1.5 0 0 1 21 6.5v11a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5v-11A1.5 1.5 0 0 1 4.5 5zM7 10l3 2.5L7 15M12.5 15H17",
  key: "M14.5 4a5.5 5.5 0 1 1-4.3 8.9L4 19.1V21h3v-2h2v-2h2l1.1-1.1A5.5 5.5 0 0 1 14.5 4zM16 8h.01",
  box: "M3 7.5 12 3l9 4.5v9L12 21l-9-4.5zM3 7.5 12 12l9-4.5M12 12v9",
  globe: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM3.5 12h17M12 3.5c2.3 2.4 3.5 5.2 3.5 8.5s-1.2 6.1-3.5 8.5c-2.3-2.4-3.5-5.2-3.5-8.5s1.2-6.1 3.5-8.5z",
  db: "M12 4c4.4 0 7.5 1.3 7.5 3s-3.1 3-7.5 3-7.5-1.3-7.5-3 3.1-3 7.5-3zM4.5 7v10c0 1.7 3.1 3 7.5 3s7.5-1.3 7.5-3V7M4.5 12c0 1.7 3.1 3 7.5 3s7.5-1.3 7.5-3",
  shield: "M12 3.5 5 6v5.5c0 4.3 3 7.8 7 9 4-1.2 7-4.7 7-9V6zM9 12l2.2 2.2L15.5 10",
  settings: "M12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6zM12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M6 18l1.4-1.4M16.6 7.4 18 6",
  tag: "M4 12.5V5a1 1 0 0 1 1-1h7.5l8 8-8.5 8.5zM8.5 8.5h.01",
}
export type IconName = keyof typeof ICON

export function Glyph({ d, tone = "peach", size = 40 }: { d: string; tone?: "peach" | "dark" | "white"; size?: number }) {
  const bg = tone === "dark" ? "bg-[var(--op-solid)]" : tone === "white" ? "bg-[var(--op-card)]" : "bg-[var(--op-peach)]"
  const stroke = tone === "dark" ? "#FFB27A" : "#C2410C"
  return (
    <span className={`flex flex-none items-center justify-center rounded-2xl ${bg}`} style={{ width: size, height: size }}>
      <svg aria-hidden="true" width={size / 2} height={size / 2} viewBox="0 0 24 24" fill="none" stroke={stroke} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>
    </span>
  )
}

