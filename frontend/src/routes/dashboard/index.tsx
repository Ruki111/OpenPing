import { Link, createFileRoute } from "@tanstack/react-router"
import { useEffect, useState } from "react"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { totals, week } from "@/lib/overview-stats"
import { Arrow, Avatar, PageHeader, PlusDisc, Skeleton, SkeletonRows, card, outlineBtn, primaryBtn } from "@/components/op"
import type { Broadcast, Counts } from "./broadcasts/-delivery"

export const Route = createFileRoute("/dashboard/")({ component: Overview })

type Row = Broadcast & { counts: Counts }
type Chat = { id: string; profile_name: string; phone: string | null; preview?: string | null; unread_count: number; can_reply: boolean; last_activity_at?: string | null }

// ponytail: totals cover the latest 200 campaigns (the list endpoint's max); add a stats endpoint if accounts outgrow it.
const LIMIT = 200

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 })
const fmt = (n: number) => compact.format(n).toLowerCase()
const pct = (part: number, whole: number) => (whole ? Math.round((part / whole) * 100) : 0)

const h2 = "m-0 text-[17px] font-semibold tracking-[-0.01em]"
const smallOutline = "flex min-h-8 items-center gap-1 rounded-full border-[1.5px] border-[var(--op-rust)] px-3 text-[13px] font-semibold text-[var(--op-rust)] no-underline"

function Overview() {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [total, setTotal] = useState(0)
  const [error, setError] = useState("")
  const [chats, setChats] = useState<Chat[] | null>(null)
  const [unread, setUnread] = useState<{ n: number; more: boolean } | null>(null)

  useEffect(() => {
    const get = (q: string) => fetch(`${API}/inbox/conversations${q}`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null))
    get("").then((d) => setChats(d?.conversations?.slice(0, 4) ?? [])).catch(() => setChats([]))
    get("?unread=true").then((d) => d && setUnread({ n: d.conversations.length, more: !!d.next_cursor })).catch(() => {})
  }, [])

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
  const v = (n: number) => (rows ? fmt(n) : <Skeleton className="my-[5px] h-10 w-24" />)
  const scope = total > LIMIT ? `Latest ${LIMIT} of ${total} campaigns` : "Across all campaigns"

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader title="Overview" subtitle="Every conversation, at a glance.">
        <Link to="/dashboard/broadcasts/new" className={primaryBtn}>
          <PlusDisc />
          New campaign
        </Link>
        <Link to="/dashboard/contacts" className={outlineBtn}>Import contacts</Link>
      </PageHeader>

      {error && <p role="alert" className="m-0 rounded-xl bg-red-50 p-3 text-sm text-red-800">{error}</p>}

      <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
        <div className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px]">
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">Messages sent</span>
            <Link to="/dashboard/broadcasts" aria-label="Open campaigns" className="flex size-9 items-center justify-center rounded-full bg-[var(--op-card)]"><Arrow light /></Link>
          </div>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{v(t.sent)}</div>
          <div className="text-[13px] text-[var(--op-peach)]">{scope}</div>
        </div>
        {[
          { label: "Delivered", value: t.delivered, chip: `${pct(t.delivered, t.sent)}%`, note: "Of everything sent" },
          { label: "Read", value: t.read, chip: `${pct(t.read, t.delivered)}%`, note: "Of everything delivered" },
        ].map((s) => (
          <div key={s.label} className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
            <div className="flex items-center justify-between">
              <span className="text-base font-semibold">{s.label}</span>
              <Link to="/dashboard/broadcasts" aria-label={`Open ${s.label} report`} className="flex size-9 items-center justify-center rounded-full border border-[var(--op-line-3)]"><Arrow /></Link>
            </div>
            <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{v(s.value)}</div>
            <div className="flex items-center gap-2 text-[13px] text-[var(--op-rust)]">
              {rows && <span className="rounded-md border border-[var(--op-peach-line)] px-[5px] py-px text-[11px] font-bold">{s.chip}</span>}
              {s.note}
            </div>
          </div>
        ))}
        <div className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">Unread chats</span>
            <Link to="/dashboard/inbox" aria-label="Open the Inbox" className="flex size-9 items-center justify-center rounded-full border border-[var(--op-line-3)]"><Arrow /></Link>
          </div>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{unread ? `${unread.n}${unread.more ? "+" : ""}` : <Skeleton className="my-[5px] h-10 w-24" />}</div>
          <div className="text-[13px] text-[var(--op-rust)]">{unread?.n ? "Waiting for a reply in the Inbox" : "You're all caught up"}</div>
        </div>
      </section>

      <div className="flex flex-wrap gap-3.5">
        <section aria-label="Message analytics" className={`${card} flex min-w-0 flex-[1.7_1_440px] flex-col gap-3.5 px-[22px] pt-5 pb-[18px]`}>
          <div className="flex items-center justify-between">
            <h2 className={h2}>Message analytics</h2>
            <span className="rounded-full bg-[var(--op-chip)] px-2.5 py-[5px] text-xs font-semibold text-[var(--op-ink-3)]">This week</span>
          </div>
          <div role="img" aria-label={`Campaign messages per day this week: ${days.map((d) => d.sent + d.scheduled).join(", ")}`} className="flex h-[196px] gap-3.5">
            {days.map((d, i) => {
              const n = d.sent + d.scheduled
              // Sent days are solid, shaded by volume; scheduled or empty days are striped pills.
              const r = n / peak
              const tone = d.sent === 0 ? "op-hatch" : r >= 0.9 ? "bg-[#7C2D12]" : r >= 0.6 ? "bg-[#E2560F]" : r >= 0.3 ? "bg-[#F48B4A]" : "bg-[#FDBA8C]"
              const top = n > 0 && n === peak
              return (
                <div key={i} className="flex min-w-0 flex-1 flex-col items-center gap-2.5">
                  <div className="flex w-full flex-1 items-end justify-center">
                    <div
                      title={n ? `${n.toLocaleString()} messages${d.scheduled ? " scheduled" : ""}` : "No messages"}
                      className={`relative w-full max-w-[54px] rounded-full ${tone}`}
                      style={{ height: n ? `${36 + r * 46}%` : "32%" }}
                    >
                      {top && (
                        <>
                          <span className="absolute -top-[34px] left-1/2 -translate-x-1/2 rounded-[7px] border border-[var(--op-peach-line)] bg-[var(--op-peach-2)] px-1.5 py-0.5 text-[11px] font-bold whitespace-nowrap text-[var(--op-rust-2)]">{fmt(n)}</span>
                          <span className="absolute top-2 left-1/2 size-2 -translate-x-1/2 rounded-full bg-[var(--op-card)] shadow-[0_0_0_2px_var(--op-rust-2)]" />
                        </>
                      )}
                    </div>
                  </div>
                  <span className={`text-[13px] ${d.today ? "font-bold text-[var(--op-ink)]" : "font-medium text-[var(--op-muted-2)]"}`}>{"SMTWTFS"[i]}</span>
                </div>
              )
            })}
          </div>
        </section>

        <section aria-label="Up next" className={`${card} flex min-w-0 flex-[1_1_250px] flex-col gap-2.5 px-[22px] py-5`}>
          <h2 className={h2}>Up next</h2>
          {next ? (
            <>
              <div className="op-display mt-1.5 text-[25px] leading-[1.15] font-semibold tracking-[-0.03em] text-[var(--op-rust-2)]">{next.name}</div>
              <div className="text-[13px] text-[var(--op-muted)]">
                {new Date(next.run_after).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })} · {next.total.toLocaleString()} contacts
              </div>
              <div className="text-xs text-[var(--op-muted)]">Template · {next.template_name}</div>
              <div className="flex-1" />
              <Link to="/dashboard/broadcasts/$id" params={{ id: String(next.id) }} className="flex min-h-12 items-center justify-center gap-2.5 rounded-full bg-[#C2410C] text-[15px] font-semibold text-white no-underline">
                <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="var(--op-card)"><path d="M3.5 11.2 20 4l-6.6 16.3-2.6-6.9z" /></svg>
                Review campaign
              </Link>
            </>
          ) : (
            <>
              <div className="op-display mt-1.5 text-[25px] leading-[1.15] font-semibold tracking-[-0.03em] text-[var(--op-rust-2)]">Nothing scheduled</div>
              <div className="text-[13px] text-[var(--op-muted)]">{rows ? "Schedule a campaign and it shows up here." : <Skeleton className="h-3.5 w-56" />}</div>
              <div className="flex-1" />
              <Link to="/dashboard/broadcasts/new" className="flex min-h-12 items-center justify-center rounded-full bg-[#C2410C] text-[15px] font-semibold text-white no-underline">New campaign</Link>
            </>
          )}
        </section>

        <section aria-label="Recent campaigns" className={`${card} flex min-w-0 flex-[1_1_250px] flex-col gap-1 px-5 pt-5 pb-3`}>
          <div className="flex items-center justify-between pb-2">
            <h2 className={h2}>Recent campaigns</h2>
            <Link to="/dashboard/broadcasts" className={smallOutline}>All</Link>
          </div>
          {(rows ?? []).slice(0, 5).map((b) => {
            const sent = ["SENT", "DELIVERED", "READ"].reduce((n, k) => n + (b.counts[k] ?? 0), 0)
            const failed = b.counts.FAILED ?? 0
            const tile = failed && !sent ? "bg-[var(--op-bad-bg)] text-[var(--op-bad)]" : b.status === "QUEUED" || b.status === "SENDING" || b.status === "WAITING" ? "bg-[var(--op-warn-bg)] text-[var(--op-warn)]" : "bg-[var(--op-peach)] text-[#C2410C]"
            return (
              <Link key={b.id} to="/dashboard/broadcasts/$id" params={{ id: String(b.id) }} className="-mx-2 flex items-center gap-3 rounded-2xl px-2 py-[7px] text-[var(--op-ink)] no-underline hover:bg-[var(--op-panel)]">
                <span className={`flex size-[30px] flex-none items-center justify-center rounded-[10px] ${tile}`}>
                  <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 10.5v3A1.5 1.5 0 0 0 5.5 15H8l7 4V5L8 9H5.5A1.5 1.5 0 0 0 4 10.5zM18.5 9.5a3.5 3.5 0 0 1 0 5" /></svg>
                </span>
                <span className="flex min-w-0 flex-col">
                  <span className="truncate text-sm font-semibold">{b.name}</span>
                  <span className="truncate text-xs text-[var(--op-muted)]">
                    {b.status === "QUEUED" && new Date(b.run_after) > new Date()
                      ? `Scheduled · ${b.total.toLocaleString()} contacts`
                      : `${sent.toLocaleString()} sent · ${pct(b.counts.READ ?? 0, sent + failed)}% read${failed ? ` · ${failed} failed` : ""}`}
                  </span>
                </span>
              </Link>
            )
          })}
          {rows && !rows.length && <p className="m-0 py-4 text-center text-[13px] text-[var(--op-muted)]">No campaigns yet.</p>}
          {!rows && <SkeletonRows n={4} avatar={30} />}
        </section>
      </div>

      <div className="flex flex-wrap gap-3.5">
        <section aria-label="Recent conversations" className={`${card} flex min-w-0 flex-[1.3_1_360px] flex-col gap-1 px-[22px] pt-5 pb-3`}>
          <div className="flex items-center justify-between pb-2">
            <h2 className={h2}>Recent conversations</h2>
            <Link to="/dashboard/inbox" className={smallOutline}>Inbox</Link>
          </div>
          {chats === null ? (
            <SkeletonRows n={4} avatar={42} />
          ) : chats.length ? (
            chats.map((c) => {
              const name = c.profile_name || (c.phone ? `+${c.phone}` : "Customer")
              return (
                <Link key={c.id} to="/dashboard/inbox" search={{ c: c.id }} className="-mx-2 flex items-center gap-3 rounded-2xl px-2 py-[7px] text-[var(--op-ink)] no-underline hover:bg-[var(--op-panel)]">
                  <span className="relative flex-none">
                    <Avatar name={name} size={42} />
                    {c.can_reply && <span className="absolute right-0 bottom-0 box-content size-2.5 rounded-full border-2 border-white bg-[#22A04B]" />}
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className={`truncate text-sm ${c.unread_count ? "font-bold" : "font-semibold"}`}>{name}</span>
                    <span className="truncate text-xs text-[var(--op-muted)]">{c.preview || (c.phone ? `+${c.phone}` : "")}</span>
                  </span>
                  {c.unread_count > 0 ? (
                    <span className="flex h-5 min-w-5 flex-none items-center justify-center rounded-full bg-[#C2410C] px-1.5 text-[11px] font-bold text-white">{c.unread_count}</span>
                  ) : (
                    <span className="flex-none text-xs text-[var(--op-muted)]">{c.last_activity_at ? new Date(c.last_activity_at).toLocaleDateString([], { day: "numeric", month: "short" }) : ""}</span>
                  )}
                </Link>
              )
            })
          ) : (
            <p className="m-0 py-4 text-center text-[13px] text-[var(--op-muted)]">No conversations yet. Customer messages show up here.</p>
          )}
        </section>

        <section aria-label="Delivery" className={`${card} flex min-w-0 flex-[1_1_280px] flex-col gap-1.5 px-[22px] pt-5 pb-[18px]`}>
          <h2 className={h2}>Delivery health</h2>
          <Gauge {...t} />
        </section>

        <WhatsAppCard />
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
              <rect width="6" height="6" fill="var(--op-peach-2)" />
              <rect width="2" height="6" fill="#E9B48F" />
            </pattern>
          </defs>
          <path d="M24 120 A96 96 0 0 1 216 120" fill="none" stroke="var(--op-chip)" strokeWidth="34" />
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
          <div className="mt-0.5 text-xs text-[var(--op-muted)]">Read rate</div>
        </div>
      </div>
      <div className="mt-2.5 flex flex-wrap justify-between gap-2 text-xs text-[var(--op-ink-2)]">
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-full bg-[#E2560F]" />Read {fmt(read)}</span>
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-full bg-[#7C2D12]" />Unread {fmt(sent - read)}</span>
        <span className="flex items-center gap-1.5"><span className="op-hatch size-3 rounded-full" />Failed {fmt(failed)}</span>
      </div>
    </>
  )
}

type Connection = {
  connected: boolean; phone_number_id?: string; display_phone_number?: string | null; verified_name?: string | null;
  configuration_error?: string | null; sending_ready?: boolean;
}
type Allowance = { known: boolean; unlimited: boolean; limit: number | null; used: number; available: number | null }

// The connected number, whether it can send right now, and Meta's 24h unique-recipient limit.
function WhatsAppCard() {
  const [conn, setConn] = useState<Connection | null>(null)
  const [room, setRoom] = useState<Allowance | null>(null)
  useEffect(() => {
    fetch(`${API}/whatsapp/connection`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setConn).catch(() => {})
    fetch(`${API}/broadcasts/allowance`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setRoom).catch(() => {})
  }, [])
  const problem = conn && (!conn.connected ? "Not connected" : conn.configuration_error || (conn.sending_ready === false ? "Sending isn't ready" : ""))
  const short = problem && /expired/i.test(problem) ? "The access token has expired, so messages can't be sent." : problem
  return (
    <section aria-label="WhatsApp number" className="op-ember flex min-w-0 flex-[1_1_250px] flex-col gap-2.5 rounded-[22px] px-[22px] py-5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">WhatsApp number</h2>
        {conn && (
          <span className={`flex items-center gap-1.5 rounded-md border px-[7px] py-0.5 text-[11px] font-semibold ${problem ? "border-[rgba(255,120,120,0.45)] text-[#FFB0A8]" : "border-[rgba(120,220,150,0.45)] text-[#9BE3B0]"}`}>
            <span className={`size-1.5 rounded-full ${problem ? "bg-[#FF7A6E]" : "bg-[#4ADE80]"}`} />
            {problem ? "Needs attention" : "Ready to send"}
          </span>
        )}
      </div>
      <div className="mt-1 font-mono text-[26px] font-medium tracking-[-0.02em] break-all">
        {conn ? conn.display_phone_number || conn.phone_number_id || "—" : <Skeleton className="my-1 h-7 w-44 bg-white/15!" />}
      </div>
      {conn?.verified_name && <div className="text-[17px] font-medium text-[#EFE6E0]">{conn.verified_name}</div>}
      {!conn?.display_phone_number && conn?.phone_number_id && <div className="text-sm text-[#D6CCC6]">Phone number ID</div>}
      {short && <p className="m-0 line-clamp-3 text-[13px] text-[#FFD2B0]" title={problem || undefined}>{short}</p>}
      <div className="flex-1" />
      {room && (
        <div className="flex flex-col gap-2">
          <div className="flex justify-between text-[15px] font-medium text-[#EFE6E0]">
            <span>Daily limit (24h)</span>
            <span>{!room.known ? "Unavailable" : room.unlimited ? "Unlimited" : `${room.used.toLocaleString()} / ${room.limit?.toLocaleString()}`}</span>
          </div>
          {room.known && !room.unlimited && room.limit ? (
            <span className="h-3 overflow-hidden rounded-full bg-white/15">
              <span className="block h-full rounded-full bg-[#FF7638]" style={{ width: `${Math.min(100, (room.used / room.limit) * 100)}%` }} />
            </span>
          ) : null}
        </div>
      )}
      {problem && (
        <Link to="/dashboard/settings" hash="whatsapp" className="mt-1 flex min-h-10 items-center justify-center rounded-full bg-[#C2410C] text-[13px] font-semibold text-white no-underline">
          {conn?.connected ? "Reconnect WhatsApp" : "Connect WhatsApp"}
        </Link>
      )}
    </section>
  )
}
