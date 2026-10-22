import { Link, createFileRoute, useNavigate, useRouteContext } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { Avatar, PageHeader, Soon, card } from "@/components/op"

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
  { id: "team", label: "Team" },
  { id: "account", label: "Account" },
] as const

const h2 = "m-0 text-[17px] font-semibold tracking-[-0.01em]"
const pill = "inline-flex min-h-10 cursor-pointer items-center justify-center rounded-full border-[1.5px] px-4 text-[13px] font-semibold no-underline disabled:opacity-50"

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 border-b border-[#F4F4F2] py-3 last:border-b-0 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
      <dt className="text-[13px] text-[#6E6E73]">{label}</dt>
      <dd className="m-0 min-w-0 text-[14px] font-medium break-all sm:text-right">{children}</dd>
    </div>
  )
}

function Copy({ value }: { value: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <span className="flex items-center gap-2">
      <code className="min-w-0 flex-1 truncate rounded-xl bg-[#F4F4F2] px-3 py-2 font-mono text-[12px]" title={value}>{value}</code>
      <button
        type="button"
        onClick={() => navigator.clipboard.writeText(value).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) })}
        className={`${pill} flex-none border-[#DADAD6] bg-white text-[#141414]`}
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </span>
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

      <div className="grid items-start gap-4 lg:grid-cols-[200px_1fr]">
        <nav aria-label="Settings sections" className="flex gap-1.5 overflow-x-auto lg:sticky lg:top-4 lg:flex-col">
          {SECTIONS.map((s) => (
            <a key={s.id} href={`#${s.id}`} className="flex-none rounded-full px-4 py-2 text-[14px] font-medium text-[#3A3A3C] no-underline hover:bg-white hover:text-[#141414] lg:rounded-xl">
              {s.label}
            </a>
          ))}
        </nav>

        <div className="flex min-w-0 flex-col gap-4">
          <section id="profile" aria-labelledby="profile-title" className={`${card} scroll-mt-4 p-6`}>
            <div className="flex flex-wrap items-center gap-4">
              <Avatar name={name} size={64} />
              <div className="min-w-0 flex-1">
                <h2 id="profile-title" className="op-display m-0 text-[22px] font-semibold tracking-[-0.02em]">{name}</h2>
                <p className="m-0 mt-0.5 text-[14px] text-[#6E6E73]">{user.email}</p>
              </div>
              <span className="flex basis-full items-center gap-2 text-[13px] text-[#6E6E73] sm:basis-auto">Editing profile <Soon /></span>
            </div>
            <dl className="m-0 mt-4">
              <Row label="First name">{user.first_name || "—"}</Row>
              <Row label="Last name">{user.last_name || "—"}</Row>
              <Row label="Email">{user.email}</Row>
              <Row label="Organization">{user.org_name || "—"}</Row>
              <Row label="Role">{role}</Row>
            </dl>
          </section>

          <section id="whatsapp" aria-labelledby="wa-title" className={`${card} scroll-mt-4 p-6`}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="wa-title" className={h2}>WhatsApp connection</h2>
              {conn && (
                <span className={`flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[12px] font-semibold ${problem ? "bg-[#FDF0F0] text-[#A12A2A] shadow-[inset_0_0_0_1px_#F2CFCF]" : "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]"}`}>
                  <span className={`size-1.5 rounded-full ${problem ? "bg-[#C0262D]" : "bg-[#22A04B]"}`} />
                  {problem ? "Needs attention" : "Ready to send"}
                </span>
              )}
            </div>
            {!conn ? (
              <p className="m-0 mt-4 text-[14px] text-[#6E6E73]">Loading…</p>
            ) : (
              <>
                {problem && <p className="m-0 mt-4 rounded-xl bg-[#FDF0F0] px-3 py-2.5 text-[13px] text-[#A12A2A]">{problem}</p>}
                {conn.connected && (
                  <dl className="m-0 mt-3">
                    <Row label="Phone number">{conn.display_phone_number || "—"}</Row>
                    <Row label="Business name">{conn.verified_name || "—"}</Row>
                    <Row label="Phone number ID"><span className="font-mono text-[13px]">{conn.phone_number_id}</span></Row>
                    <Row label="WhatsApp Business Account ID"><span className="font-mono text-[13px]">{conn.waba_id}</span></Row>
                    <Row label="Access token"><span className="font-mono text-[13px]">{conn.token_hint}</span></Row>
                    <Row label="Last updated">{conn.connected_at ? new Date(conn.connected_at).toLocaleString() : "—"}</Row>
                    <Row label="Daily messaging limit">
                      {!room ? "–" : !room.known ? "Unavailable" : room.unlimited ? "Unlimited" : `${room.used.toLocaleString()} of ${room.limit?.toLocaleString()} used in 24h`}
                    </Row>
                  </dl>
                )}
                {fromEnv ? (
                  <p className="m-0 mt-4 rounded-xl bg-[#FFF8E6] px-3 py-2.5 text-[13px] text-[#8A5A00] shadow-[inset_0_0_0_1px_#F3DFAE]">
                    These credentials come from the server environment (<code className="font-mono">META_*</code> in <code className="font-mono">api/.env</code>). Update them there and restart the API, or set{" "}
                    <code className="font-mono">META_CREDENTIALS_SOURCE=database</code> to manage them here.
                  </p>
                ) : (
                  <div className="mt-4 flex flex-wrap gap-2">
                    <Link to="/onboarding" className={`${pill} border-[#C2410C] bg-[#C2410C] text-white`}>{conn.connected ? "Update credentials" : "Connect WhatsApp"}</Link>
                    {conn.connected && (
                      <button type="button" onClick={disconnect} disabled={busy} className={`${pill} border-[#F2CFCF] bg-[#FDF0F0] text-[#A12A2A]`}>
                        {busy ? "Disconnecting…" : "Disconnect"}
                      </button>
                    )}
                  </div>
                )}
              </>
            )}
          </section>

          <section id="webhook" aria-labelledby="wh-title" className={`${card} scroll-mt-4 p-6`}>
            <h2 id="wh-title" className={h2}>Webhook</h2>
            <p className="m-0 mt-1.5 text-[13px] text-[#6E6E73]">
              Paste these into Meta App Dashboard → WhatsApp → Configuration so delivery updates, replies and template reviews reach OpenPing.
            </p>
            {conn?.webhook_url ? (
              <div className="mt-4 flex flex-col gap-3">
                <label className="flex flex-col gap-1.5 text-[13px] font-medium">Callback URL<Copy value={conn.webhook_url} /></label>
                {conn.webhook_verify_token && <label className="flex flex-col gap-1.5 text-[13px] font-medium">Verify token<Copy value={conn.webhook_verify_token} /></label>}
              </div>
            ) : (
              <p className="m-0 mt-4 text-[13px] text-[#6E6E73]">
                {conn && !conn.connected ? "Connect WhatsApp first." : "Only people who can manage the WhatsApp connection can see these."}
              </p>
            )}
          </section>

          <section id="team" aria-labelledby="team-title" className={`${card} scroll-mt-4 p-6`}>
            <div className="flex items-center justify-between gap-3">
              <h2 id="team-title" className={h2}>Team</h2>
              <Soon />
            </div>
            <p className="m-0 mt-1.5 text-[13px] text-[#6E6E73]">Invite teammates, set their roles and assign conversations.</p>
          </section>

          <section id="account" aria-labelledby="acct-title" className={`${card} scroll-mt-4 p-6`}>
            <h2 id="acct-title" className={h2}>Account</h2>
            <div className="mt-2 flex flex-col">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#F4F4F2] py-3">
                <span className="text-[14px]">Password</span>
                <span className="flex items-center gap-2 text-[13px] text-[#6E6E73]">Change password <Soon /></span>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 py-3">
                <span className="text-[14px]">Sign out of OpenPing on this device</span>
                <button type="button" onClick={logout} className={`${pill} border-[#DADAD6] bg-white text-[#141414]`}>Log out</button>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}
