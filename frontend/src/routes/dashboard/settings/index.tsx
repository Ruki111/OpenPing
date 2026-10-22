import { Link, createFileRoute, useNavigate, useRouteContext } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { Avatar, PageHeader, Soon, card } from "@/components/op"
import { Glyph, ICON, type IconName } from "@/components/site-cards"

export const Route = createFileRoute("/dashboard/settings/")({ component: Settings })

type Connection = {
  connected: boolean
  source?: "environment" | "database"
  waba_id?: string
  phone_number_id?: string
  display_phone_number?: string | null
  verified_name?: string | null
  token_hint?: string
  connected_at?: string | null
  webhook_url?: string
  webhook_verify_token?: string
  configuration_error?: string | null
  sending_ready?: boolean
}
type Allowance = { known: boolean; unlimited: boolean; limit: number | null; used: number; available: number | null }

const SECTIONS = [
  { id: "profile", label: "Profile" },
  { id: "whatsapp", label: "WhatsApp" },
  { id: "webhook", label: "Webhook" },
  { id: "account", label: "Account" },
] as const

const h2 = "m-0 text-[17px] font-semibold tracking-[-0.01em]"
const pill = "inline-flex min-h-10 cursor-pointer items-center justify-center rounded-full px-4 text-[13px] font-semibold no-underline disabled:opacity-50"
const big = "op-display text-[34px] leading-none font-semibold tracking-[-0.04em]"

// A labelled value in a soft tile, like the Developers settings grid.
function Tile({ icon, label, value, mono }: { icon: IconName; label: string; value: React.ReactNode; mono?: boolean }) {
  return (
    <div className="flex min-w-0 items-center gap-3 rounded-2xl bg-[#FAFAF8] p-3.5">
      <Glyph d={ICON[icon]} size={36} />
      <div className="min-w-0">
        <div className="text-[12px] text-[#6E6E73]">{label}</div>
        <div className={`truncate text-[14px] font-semibold ${mono ? "font-mono text-[13px]" : ""}`} title={typeof value === "string" ? value : undefined}>{value}</div>
      </div>
    </div>
  )
}

function DarkCopy({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[12px] font-semibold text-[#D6CCC6]">{label}</span>
      <span className="flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded-xl bg-white/8 px-3 py-2.5 font-mono text-[12px] text-[#F5F0EC] shadow-[inset_0_0_0_1px_rgba(255,255,255,0.08)]" title={value}>{value}</code>
        <button
          type="button"
          onClick={() => navigator.clipboard.writeText(value).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) })}
          className={`${pill} flex-none border-0 bg-white text-[#141414]`}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </span>
    </div>
  )
}

function ActionRow({ icon, title, sub, children }: { icon: IconName; title: string; sub: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-[#FAFAF8] p-3.5">
      <Glyph d={ICON[icon]} size={36} />
      <div className="min-w-0 flex-1">
        <div className="text-[14px] font-semibold">{title}</div>
        <div className="text-[12px] text-[#6E6E73]">{sub}</div>
      </div>
      {children}
    </div>
  )
}

function Settings() {
  const navigate = useNavigate()
  const { user } = useRouteContext({ from: "/dashboard" })
  const [conn, setConn] = useState<Connection | null>(null)
  const [room, setRoom] = useState<Allowance | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    fetch(`${API}/whatsapp/connection`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setConn).catch(() => {})
    fetch(`${API}/broadcasts/allowance`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setRoom).catch(() => {})
  }, [])

  const name = `${user.first_name ?? ""} ${user.last_name ?? ""}`.trim() || user.email
  const role = user.role_type ? user.role_type.charAt(0).toUpperCase() + user.role_type.slice(1).toLowerCase() : "—"
  const fromEnv = conn?.source === "environment"
  const problem = conn && (!conn.connected ? "Not connected" : conn.configuration_error || (conn.sending_ready === false ? "Sending isn't ready" : ""))
  const expired = !!problem && /expired/i.test(problem)
  const limitText = !room ? "–" : !room.known ? "–" : room.unlimited ? "∞" : `${room.used.toLocaleString()}/${room.limit?.toLocaleString()}`

  async function disconnect() {
    if (!window.confirm("Disconnect WhatsApp? Campaigns and inbox replies stop until you connect again. Your contacts, templates and history are kept.")) return
    setBusy(true)
    try {
      const res = await fetch(`${API}/whatsapp/connection`, { method: "DELETE", credentials: "include" })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) toast.error(formatError(data.detail, "Could not disconnect"))
      else {
        toast.success("WhatsApp disconnected")
        setConn({ connected: false, source: conn?.source })
      }
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  async function logout() {
    try {
      await fetch(`${API}/auth/logout`, { method: "POST", credentials: "include" })
    } finally {
      navigate({ to: "/login" })
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader title="Settings" subtitle="Your profile, WhatsApp connection and account." />

      <section aria-label="At a glance" className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
        <div className="op-flame col-span-2 flex items-center gap-4 rounded-[22px] p-5">
          <span className="rounded-full ring-4 ring-white/25"><Avatar name={name} size={64} /></span>
          <div className="min-w-0">
            <div className="op-display truncate text-[24px] leading-tight font-semibold tracking-[-0.02em]">{name}</div>
            <div className="truncate text-[13px] text-[#FFE6D5]">{user.email}</div>
            <div className="mt-2 flex flex-wrap gap-1.5 text-[11px] font-semibold">
              <span className="rounded-md border border-white/40 px-2 py-0.5">{role}</span>
              {user.org_name && <span className="rounded-md border border-white/40 px-2 py-0.5">{user.org_name}</span>}
            </div>
          </div>
        </div>
        <a href="#whatsapp" className={`${card} flex flex-col gap-2 px-5 py-[18px] text-[#141414] no-underline`}>
          <span className="flex items-center justify-between">
            <span className="text-[15px] font-semibold">WhatsApp</span>
            <span className={`size-2.5 rounded-full ${!conn ? "bg-[#DADAD6]" : problem ? "bg-[#C0262D]" : "bg-[#22A04B]"}`} />
          </span>
          <span className={`${big} ${problem ? "text-[#A12A2A]" : ""}`}>{!conn ? "–" : problem ? (expired ? "Expired" : "Off") : "Live"}</span>
          <span className="text-[13px] text-[#9A3412]">{!conn ? "Checking…" : problem ? (expired ? "Access token expired" : problem) : "Ready to send"}</span>
        </a>
        <div className={`${card} flex flex-col gap-2 px-5 py-[18px]`}>
          <span className="text-[15px] font-semibold">Daily limit</span>
          <span className={big}>{limitText}</span>
          <span className="text-[13px] text-[#9A3412]">{room && !room.known ? "Unavailable right now" : "People messaged in 24h"}</span>
        </div>
      </section>

      <nav aria-label="Settings sections" className="flex gap-1.5 overflow-x-auto">
        {SECTIONS.map((s) => (
          <a key={s.id} href={`#${s.id}`} className="flex min-h-8 flex-none items-center rounded-full border border-[#EEEEEA] bg-white px-3.5 text-[13px] font-semibold text-[#141414] no-underline hover:border-[#141414]">
            {s.label}
          </a>
        ))}
      </nav>

      <div className="grid items-start gap-3.5 lg:grid-cols-12">
        <section id="profile" aria-labelledby="profile-title" className={`${card} flex min-w-0 scroll-mt-4 flex-col gap-4 p-5 sm:p-6 lg:col-span-7`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-3">
              <Glyph d={ICON.users} tone="dark" size={38} />
              <h2 id="profile-title" className={h2}>Profile</h2>
            </span>
            <span className="flex items-center gap-2 text-[12px] text-[#6E6E73]">Editing <Soon /></span>
          </div>
          <div className="grid gap-2.5 sm:grid-cols-2">
            <Tile icon="users" label="First name" value={user.first_name || "—"} />
            <Tile icon="users" label="Last name" value={user.last_name || "—"} />
            <Tile icon="inbox" label="Email" value={user.email} />
            <Tile icon="contacts" label="Organization" value={user.org_name || "—"} />
            <Tile icon="shield" label="Role" value={role} />
          </div>
        </section>

        <section id="account" aria-labelledby="acct-title" className={`${card} flex min-w-0 scroll-mt-4 flex-col gap-4 p-5 sm:p-6 lg:col-span-5`}>
          <span className="flex items-center gap-3">
            <Glyph d={ICON.key} tone="dark" size={38} />
            <h2 id="acct-title" className={h2}>Account</h2>
          </span>
          <ActionRow icon="key" title="Password" sub="Change the password you sign in with">
            <Soon />
          </ActionRow>
          <ActionRow icon="contacts" title="Team" sub="Invite teammates and set their roles">
            <Soon />
          </ActionRow>
          <ActionRow icon="terminal" title="Log out" sub="Sign out of OpenPing on this device">
            <button type="button" onClick={logout} className={`${pill} border-[1.5px] border-[#9A3412] bg-transparent text-[#9A3412]`}>Log out</button>
          </ActionRow>
        </section>

        <section id="whatsapp" aria-labelledby="wa-title" className={`${card} flex min-w-0 scroll-mt-4 flex-col gap-4 p-5 sm:p-6 lg:col-span-7`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-3">
              <Glyph d={ICON.phone} tone="dark" size={38} />
              <h2 id="wa-title" className={h2}>WhatsApp connection</h2>
            </span>
            {conn && (
              <span className={`flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[12px] font-semibold ${problem ? "bg-[#FDF0F0] text-[#A12A2A] shadow-[inset_0_0_0_1px_#F2CFCF]" : "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]"}`}>
                <span className={`size-1.5 rounded-full ${problem ? "bg-[#C0262D]" : "bg-[#22A04B]"}`} />
                {problem ? "Needs attention" : "Ready to send"}
              </span>
            )}
          </div>
          {!conn ? (
            <p className="m-0 text-[14px] text-[#6E6E73]">Loading…</p>
          ) : (
            <>
              {problem && <p className="m-0 rounded-2xl bg-[#FDF0F0] px-4 py-3 text-[13px] leading-relaxed text-[#A12A2A]">{problem}</p>}
              {conn.connected && (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <Tile icon="phone" label="Phone number" value={conn.display_phone_number || "—"} />
                  <Tile icon="check" label="Business name" value={conn.verified_name || "—"} />
                  <Tile icon="tag" label="Phone number ID" value={conn.phone_number_id ?? "—"} mono />
                  <Tile icon="db" label="Business Account ID" value={conn.waba_id ?? "—"} mono />
                  <Tile icon="key" label="Access token" value={conn.token_hint ?? "—"} mono />
                  <Tile icon="clock" label="Last updated" value={conn.connected_at ? new Date(conn.connected_at).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "—"} />
                </div>
              )}
              {fromEnv ? (
                <p className="m-0 rounded-2xl bg-[#FFF8E6] px-4 py-3 text-[13px] leading-relaxed text-[#8A5A00] shadow-[inset_0_0_0_1px_#F3DFAE]">
                  These credentials come from the server environment (<code className="font-mono">META_*</code> in <code className="font-mono">api/.env</code>). Update them there and restart the API, or set{" "}
                  <code className="font-mono">META_CREDENTIALS_SOURCE=database</code> to manage them here.
                </p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  <Link to="/onboarding" className={`${pill} bg-[#C2410C] text-white`}>{conn.connected ? "Update credentials" : "Connect WhatsApp"}</Link>
                  {conn.connected && (
                    <button type="button" onClick={disconnect} disabled={busy} className={`${pill} border border-[#F2CFCF] bg-[#FDF0F0] text-[#A12A2A]`}>
                      {busy ? "Disconnecting…" : "Disconnect"}
                    </button>
                  )}
                </div>
              )}
            </>
          )}
        </section>

        <section id="webhook" aria-labelledby="wh-title" className="op-ember flex min-w-0 scroll-mt-4 flex-col gap-4 rounded-[22px] p-5 sm:p-6 lg:col-span-5">
          <span className="flex items-center gap-3">
            <Glyph d={ICON.globe} tone="dark" size={38} />
            <h2 id="wh-title" className={h2}>Webhook</h2>
          </span>
          <p className="m-0 text-[13px] leading-relaxed text-[#D6CCC6]">
            Paste these into Meta App Dashboard → WhatsApp → Configuration so delivery updates, replies and template reviews reach OpenPing.
          </p>
          {conn?.webhook_url ? (
            <>
              <DarkCopy label="Callback URL" value={conn.webhook_url} />
              {conn.webhook_verify_token && <DarkCopy label="Verify token" value={conn.webhook_verify_token} />}
            </>
          ) : (
            <p className="m-0 rounded-2xl bg-white/8 px-4 py-3 text-[13px] text-[#D6CCC6]">
              {conn && !conn.connected ? "Connect WhatsApp first." : "Only people who can manage the WhatsApp connection can see these."}
            </p>
          )}
        </section>
      </div>
    </div>
  )
}
