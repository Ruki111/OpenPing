import { Link, createFileRoute } from "@tanstack/react-router"
import { useEffect, useState } from "react"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { totals, week } from "@/lib/overview-stats"
import type { Broadcast, Counts } from "./broadcasts/-delivery"

export const Route = createFileRoute("/dashboard/")({ component: Overview })

type Row = Broadcast & { counts: Counts }

// ponytail: totals cover the latest 200 campaigns (the list endpoint's max); add a stats endpoint if accounts outgrow it.
const LIMIT = 200

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 })
const fmt = (n: number) => compact.format(n).toLowerCase()
const pct = (part: number, whole: number) => (whole ? Math.round((part / whole) * 100) : 0)

const card = "rounded-[22px] border border-[#EEEEEA] bg-white"
const h2 = "m-0 text-[17px] font-semibold tracking-[-0.01em]"
const outlineBtn = "flex min-h-8 items-center gap-1 rounded-full border-[1.5px] border-[#9A3412] px-3 text-[13px] font-semibold text-[#9A3412] no-underline"

function Arrow({ light }: { light?: boolean }) {
  return (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={light ? "#7C2D12" : "#141414"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M7 17 17 7M8 7h9v9" />
    </svg>
  )
}

function Soon() {
  return <span className="rounded-md bg-[#FFE6D5] px-1.5 py-0.5 text-[11px] font-semibold text-[#9A3412]">Coming soon</span>
}

function Overview() {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [total, setTotal] = useState(0)
  const [error, setError] = useState("")

  useEffect(() => {
    fetch(`${API}/broadcasts?limit=${LIMIT}`, { credentials: "include" })
      .then(async (res) => {
        const data = await res.json().catch(() => ({}))
        if (!res.ok) throw new Error(formatError(data.detail, "Could not load campaigns"))
        setRows(data.broadcasts ?? [])
        setTotal(data.total ?? 0)
      })
      .catch((e: Error) => setError(e.message))
  }, [])

  const t = totals(rows ?? [])
  const days = week(rows ?? [])
  const peak = Math.max(1, ...days.map((d) => d.sent + d.scheduled))
  const now = new Date()
  const next = (rows ?? [])
    .filter((r) => r.status === "QUEUED" && new Date(r.run_after) > now)
    .sort((a, b) => a.run_after.localeCompare(b.run_after))[0]
  const v = (n: number) => (rows ? fmt(n) : "–")
  const scope = total > LIMIT ? `Latest ${LIMIT} of ${total} campaigns` : "Across all campaigns"

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="op-display m-0 text-[34px] leading-tight font-bold tracking-[0.011em]">Overview</h1>
          <div className="mt-1.5 text-[15px] text-[#6E6E73]">Every conversation, at a glance.</div>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <Link to="/dashboard/broadcasts/new" className="flex min-h-[46px] items-center gap-2.5 rounded-full bg-[#C2410C] pr-[22px] pl-2 text-[15px] font-semibold text-white no-underline shadow-[0_1px_2px_rgba(124,45,18,0.2)]">
            <span className="flex size-8 items-center justify-center rounded-full bg-white/18">
              <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="2.2" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg>
            </span>
            New campaign
          </Link>
          <Link to="/dashboard/contacts" className="flex min-h-[46px] items-center rounded-full border-[1.5px] border-[#9A3412] px-[22px] text-[15px] font-semibold text-[#9A3412] no-underline">
            Import contacts
          </Link>
        </div>
      </header>

      {error && <p role="alert" className="m-0 rounded-xl bg-red-50 p-3 text-sm text-red-800">{error}</p>}

      <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px]">
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">Messages sent</span>
            <Link to="/dashboard/broadcasts" aria-label="Open campaigns" className="flex size-9 items-center justify-center rounded-full bg-white"><Arrow light /></Link>
          </div>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{v(t.sent)}</div>
          <div className="text-[13px] text-[#FFE6D5]">{scope}</div>
        </div>
        {[
          { label: "Delivered", value: t.delivered, chip: `${pct(t.delivered, t.sent)}%`, note: "Of everything sent" },
          { label: "Read", value: t.read, chip: `${pct(t.read, t.delivered)}%`, note: "Of everything delivered" },
        ].map((s) => (
          <div key={s.label} className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
            <div className="flex items-center justify-between">
              <span className="text-base font-semibold">{s.label}</span>
              <Link to="/dashboard/broadcasts" aria-label={`Open ${s.label} report`} className="flex size-9 items-center justify-center rounded-full border border-[#DADAD6]"><Arrow /></Link>
            </div>
            <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{v(s.value)}</div>
            <div className="flex items-center gap-2 text-[13px] text-[#9A3412]">
              {rows && <span className="rounded-md border border-[#F1CDB3] px-[5px] py-px text-[11px] font-bold">{s.chip}</span>}
              {s.note}
            </div>
          </div>
        ))}
        <div className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
          <span className="text-base font-semibold">Replies</span>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em] text-[#DADAD6]">–</div>
          <div><Soon /></div>
        </div>
      </section>

      <div className="flex flex-wrap gap-3.5">
        <section aria-label="Message analytics" className={`${card} flex min-w-0 flex-[1.7_1_440px] flex-col gap-3.5 px-[22px] pt-5 pb-[18px]`}>
          <div className="flex items-center justify-between">
            <h2 className={h2}>Message analytics</h2>
            <span className="rounded-full bg-[#F4F4F2] px-2.5 py-[5px] text-xs font-semibold text-[#57575B]">This week</span>
          </div>
          <div role="img" aria-label={`Campaign messages per day this week: ${days.map((d) => d.sent + d.scheduled).join(", ")}`} className="flex h-[196px] gap-3.5">
            {days.map((d, i) => {
              const n = d.sent + d.scheduled
              const tone = d.scheduled ? "op-hatch" : d.today ? "bg-[#F48B4A]" : n === peak ? "bg-[#7C2D12]" : "bg-[#E2560F]"
              return (
                <div key={i} className="flex min-w-0 flex-1 flex-col items-center gap-2.5">
                  <div className="flex w-full flex-1 items-end justify-center">
                    <div
                      title={`${n.toLocaleString()} messages${d.scheduled ? " scheduled" : ""}`}
                      className={`relative w-full max-w-[54px] rounded-full ${n ? tone : "bg-[#F4F4F2]"}`}
                      style={{ height: n ? `${Math.max(12, (n / peak) * 92)}%` : "8%" }}
                    >
                      {d.today && n > 0 && (
                        <span className="absolute -top-[34px] left-1/2 -translate-x-1/2 rounded-[7px] border border-[#F1CDB3] bg-[#FFF5EE] px-1.5 py-0.5 text-[11px] font-bold whitespace-nowrap text-[#7C2D12]">{fmt(n)}</span>
                      )}
                    </div>
                  </div>
                  <span className={`text-[13px] ${d.today ? "font-bold text-[#141414]" : "font-medium text-[#8A8A8E]"}`}>{"SMTWTFS"[i]}</span>
                </div>
              )
            })}
          </div>
        </section>

        <section aria-label="Up next" className={`${card} flex min-w-0 flex-[1_1_250px] flex-col gap-2.5 px-[22px] py-5`}>
          <h2 className={h2}>Up next</h2>
          {next ? (
            <>
              <div className="op-display mt-1.5 text-[25px] leading-[1.15] font-semibold tracking-[-0.03em] text-[#7C2D12]">{next.name}</div>
              <div className="text-[13px] text-[#6E6E73]">
                {new Date(next.run_after).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })} · {next.total.toLocaleString()} contacts
              </div>
              <div className="text-xs text-[#6E6E73]">Template · {next.template_name}</div>
              <div className="flex-1" />
              <Link to="/dashboard/broadcasts/$id" params={{ id: String(next.id) }} className="flex min-h-12 items-center justify-center gap-2.5 rounded-full bg-[#C2410C] text-[15px] font-semibold text-white no-underline">
                <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="#FFFFFF"><path d="M3.5 11.2 20 4l-6.6 16.3-2.6-6.9z" /></svg>
                Review campaign
              </Link>
            </>
          ) : (
            <>
              <div className="op-display mt-1.5 text-[25px] leading-[1.15] font-semibold tracking-[-0.03em] text-[#7C2D12]">Nothing scheduled</div>
              <div className="text-[13px] text-[#6E6E73]">{rows ? "Schedule a campaign and it shows up here." : "Loading…"}</div>
              <div className="flex-1" />
              <Link to="/dashboard/broadcasts/new" className="flex min-h-12 items-center justify-center rounded-full bg-[#C2410C] text-[15px] font-semibold text-white no-underline">New campaign</Link>
            </>
          )}
        </section>

        <section aria-label="Live flows" className={`${card} flex min-w-0 flex-[1_1_250px] flex-col gap-2.5 px-5 pt-5 pb-3.5`}>
          <div className="flex items-center justify-between">
            <h2 className={h2}>Live flows</h2>
            <Link to="/dashboard/automation" className={outlineBtn}>Open</Link>
          </div>
          <div className="op-hatch flex flex-1 flex-col items-center justify-center gap-2 rounded-2xl p-4 text-center text-[13px] text-[#6E6E73]">
            <Soon />
            Automated flows will be listed here.
          </div>
        </section>
      </div>

      <div className="flex flex-wrap gap-3.5">
        <section aria-label="Team" className={`${card} flex min-w-0 flex-[1.3_1_360px] flex-col gap-2.5 px-[22px] pt-5 pb-5`}>
          <h2 className={h2}>Team on the inbox</h2>
          <div className="op-hatch flex flex-1 flex-col items-center justify-center gap-2 rounded-2xl p-4 text-center text-[13px] text-[#6E6E73]">
            <Soon />
            See who is chatting with whom, live.
          </div>
        </section>

        <section aria-label="Delivery" className={`${card} flex min-w-0 flex-[1_1_280px] flex-col gap-1.5 px-[22px] pt-5 pb-[18px]`}>
          <h2 className={h2}>Delivery health</h2>
          <Gauge {...t} />
        </section>

        <section aria-label="API" className="op-ember flex min-w-0 flex-[1_1_250px] flex-col gap-2.5 rounded-[22px] px-[22px] py-5">
          <div className="flex items-center justify-between">
            <h2 className={h2}>API calls today</h2>
            <span className="rounded-md border border-[rgba(255,178,122,0.4)] px-[7px] py-0.5 text-[11px] font-semibold text-[#FFB27A]">SDK</span>
          </div>
          <div className="mt-2 font-mono text-[40px] font-medium tracking-[-0.03em] text-white/30">–</div>
          <div className="text-xs text-[#D6CCC6]">Public API and SDK are coming soon.</div>
        </section>
      </div>
    </div>
  )
}

// Half-donut: read / delivered-but-unread / failed, as shares of everything Meta accepted or failed.
function Gauge({ sent, read, failed }: ReturnType<typeof totals>) {
  const all = sent + failed
  const ARC = Math.PI * 96
  const gap = 4
  const segs = [
    { n: read, stroke: "#E2560F" },
    { n: sent - read, stroke: "#7C2D12" },
    { n: failed, stroke: "url(#opHatch)" },
  ]
  let offset = 0
  return (
    <>
      <div className="relative flex justify-center pt-2.5">
        <svg role="img" aria-label={all ? `${pct(read, all)}% read, ${pct(sent - read, all)}% not read yet, ${pct(failed, all)}% failed` : "No messages yet"} width="240" height="132" viewBox="0 0 240 132">
          <defs>
            <pattern id="opHatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="#FFF5EE" />
              <rect width="2" height="6" fill="#E9B48F" />
            </pattern>
          </defs>
          <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="#F4F4F2" strokeWidth="34" />
          {all > 0 &&
            segs.map((s, i) => {
              const len = (s.n / all) * ARC
              const el = len > 0 && (
                <path key={i} d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke={s.stroke} strokeWidth="34" strokeDasharray={`${Math.max(0, len - gap)} 400`} strokeDashoffset={-offset} />
              )
              offset += len
              return el
            })}
        </svg>
        <div className="absolute inset-x-0 bottom-0 text-center">
          <div className="op-display text-[40px] leading-none font-semibold tracking-[-0.04em]">{all ? `${pct(read, all)}%` : "–"}</div>
          <div className="mt-0.5 text-xs text-[#6E6E73]">Read rate</div>
        </div>
      </div>
      <div className="mt-2.5 flex flex-wrap justify-between gap-2 text-xs text-[#3A3A3C]">
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-full bg-[#E2560F]" />Read {fmt(read)}</span>
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-full bg-[#7C2D12]" />Unread {fmt(sent - read)}</span>
        <span className="flex items-center gap-1.5"><span className="op-hatch size-3 rounded-full" />Failed {fmt(failed)}</span>
      </div>
    </>
  )
}
