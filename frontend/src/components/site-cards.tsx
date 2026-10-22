import { Link } from "@tanstack/react-router"

import { Avatar } from "@/components/op"

// Bento cards for the public site, drawn like the dashboard's own cards. They illustrate what each
// feature looks like, so they carry shapes and labels only, never made-up numbers.

const card = "rounded-[24px] border border-[#EEEEEA] bg-white p-5 sm:p-6"
const h3 = "op-display m-0 text-[22px] font-semibold tracking-[-0.02em]"
const sub = "m-0 mt-1.5 text-[14px] leading-relaxed text-[#6E6E73]"

function More({ hash, light }: { hash: string; light?: boolean }) {
  if (hash === "") return null
  return (
    <Link
      to="/features"
      hash={hash}
      aria-label={`More about ${hash}`}
      className={`flex size-9 flex-none items-center justify-center rounded-full ${light ? "bg-white" : "border border-[#DADAD6]"}`}
    >
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={light ? "#7C2D12" : "#141414"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M7 17 17 7M8 7h9v9" /></svg>
    </Link>
  )
}

// Same pill bars as the Overview chart: solid for sent days, striped for scheduled.
const WEEK = [
  { h: 46, tone: "op-hatch" },
  { h: 70, tone: "bg-[#FFE6D5]" },
  { h: 58, tone: "bg-[#FDBA8C]" },
  { h: 92, tone: "bg-white" },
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
            <p className="m-0 mt-1.5 text-[14px] leading-relaxed text-[#FFE6D5]">Send approved templates to thousands, now or on a schedule.</p>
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
            <span className="text-[12px] text-[#FFE6D5]">{"SMTWTFS"[i]}</span>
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
      <div aria-hidden="true" className="flex flex-1 flex-col gap-2.5 rounded-[20px] bg-[#FCFCFB] p-4 text-[13px] leading-snug shadow-[inset_0_0_0_1px_#F1F1EF]">
        <div className="flex items-center gap-2.5 pb-1">
          <Avatar name="Inbox customer" size={32} />
          <span className="h-2 w-24 min-w-0 shrink rounded-full bg-[#141414]" />
          <span className="ml-auto flex-none rounded-md bg-[#EEF8F1] px-1.5 py-px text-[10px] font-semibold whitespace-nowrap text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]">Session open</span>
        </div>
        <span className="self-center rounded-full border border-[#EEEEEA] bg-white px-2.5 py-0.5 text-[10px] font-semibold text-[#57575B]">Today</span>
        <p className="m-0 max-w-[78%] self-start rounded-[18px_18px_18px_6px] bg-[#F2F2F0] px-3 py-2">Hi! Is the offer still on?</p>
        <p className="m-0 max-w-[78%] self-end rounded-[18px_18px_6px_18px] bg-[linear-gradient(150deg,#C8470B,#9A3412)] px-3 py-2 text-white">Yes, until Sunday. Want the link?</p>
        <div className="mt-auto flex items-center gap-2 rounded-full border border-[#DADAD6] bg-white py-1 pr-1 pl-3.5">
          <span className="flex-1 text-[12px] text-[#8A8A8E]">Write a reply…</span>
          <span className="flex size-7 items-center justify-center rounded-full bg-[#C2410C]">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="#FFFFFF"><path d="M3.5 11.2 20 4l-6.6 16.3-2.6-6.9z" /></svg>
          </span>
        </div>
      </div>
    </div>
  )
}

export function ContactsCard({ more = true, bare = false, className = "" }: { more?: boolean; bare?: boolean; className?: string }) {
  const rows = [
    { seed: "Contact one", w: "w-24", chip: "Subscribed", tone: "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]" },
    { seed: "Contact two", w: "w-20", chip: "Subscribed", tone: "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]" },
    { seed: "Contact six", w: "w-28", chip: "Opted out", tone: "bg-[#FDF0F0] text-[#A12A2A] shadow-[inset_0_0_0_1px_#F2CFCF]" },
    { seed: "Contact ten", w: "w-16", chip: "Subscribed", tone: "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]" },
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
          <li key={r.seed} className="flex items-center gap-3 border-b border-[#F4F4F2] py-2 last:border-b-0">
            <Avatar name={r.seed} size={34} />
            <span className={`h-2 rounded-full bg-[#141414] ${r.w}`} />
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
            <rect width="6" height="6" fill="#FFF5EE" />
            <rect width="2" height="6" fill="#E9B48F" />
          </pattern>
        </defs>
        <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="#E2560F" strokeWidth="34" strokeDasharray="200 400" />
        <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="#7C2D12" strokeWidth="34" strokeDasharray="60 400" strokeDashoffset="-205" />
        <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="url(#homeHatch)" strokeWidth="34" strokeDasharray="32 400" strokeDashoffset="-270" />
      </svg>
      <div className="flex justify-between text-[12px] text-[#3A3A3C]">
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
      <div aria-hidden="true" className="rounded-[20px] bg-[#F4F1EC] p-3">
        <div className="overflow-hidden rounded-[14px_14px_14px_4px] bg-white text-[13px] leading-[1.45] text-[#3A3A3C] shadow-[0_1px_1px_rgba(20,20,20,0.06)]">
          <div className="px-3 py-2.5">
            <b className="mb-1 block font-semibold text-[#141414]">Order <Chip>{"{{1}}"}</Chip> shipped</b>
            Hi <Chip>{"{{2}}"}</Chip>, your order is on its way and should arrive by <Chip>{"{{3}}"}</Chip>.
          </div>
          <span className="block border-t border-[#F1F1EF] py-1.5 text-center text-[12px] font-semibold text-[#C2410C]">Track order</span>
        </div>
      </div>
      <span className="w-fit rounded-md bg-[#EEF8F1] px-2 py-0.5 text-[11px] font-semibold text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]">APPROVED</span>
    </div>
  )
}

function Chip({ children }: { children: string }) {
  return <span className="rounded bg-[#FFE6D5] px-1 font-mono text-[11px] text-[#9A3412]">{children}</span>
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
          <li key={s} className="flex items-center gap-3 rounded-2xl bg-[#FAFAF8] px-3 py-2.5 text-[14px] font-semibold">
            <span className={`flex size-7 flex-none items-center justify-center rounded-full text-[12px] text-white ${i === 3 ? "bg-[#C2410C]" : "bg-[#141414]"}`}>{i + 1}</span>
            {s}
          </li>
        ))}
      </ol>
    </div>
  )
}

