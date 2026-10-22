import { Link, createFileRoute, useNavigate, useRouteContext, useRouterState } from "@tanstack/react-router"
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
  webhook_url?: string
  webhook_verify_token?: string
  configuration_error?: string | null
  sending_ready?: boolean
}
type Allowance = { known: boolean; unlimited: boolean; limit: number | null; used: number }

// One section at a time; the hash (#whatsapp) picks the tab so other pages can link straight to it.
const TABS = [
  { id: "profile", label: "Profile" },
  { id: "whatsapp", label: "WhatsApp" },
  { id: "account", label: "Account" },
] as const
type Tab = (typeof TABS)[number]["id"]

const btn = "inline-flex min-h-9 cursor-pointer items-center justify-center rounded-full px-4 text-[13px] font-semibold no-underline disabled:opacity-50"

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4 border-t border-[#F1F1EF] py-3.5 first:border-t-0">
      <span className="flex-none text-[14px] text-[#6E6E73]">{label}</span>
      <span className="min-w-0 truncate text-right text-[14px] font-medium">{children}</span>
    </div>
  )
}

function Heading({ children }: { children: React.ReactNode }) {
  return <h2 className="m-0 mt-6 mb-1 text-[13px] font-semibold text-[#6E6E73]">{children}</h2>
}

function CopyRow({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <Row label={label}>
      <span className="flex items-center justify-end gap-3">
        <span className="truncate font-mono text-[12px]" title={value}>{value}</span>
        <button
          type="button"
          onClick={() => navigator.clipboard.writeText(value).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) })}
          className="flex-none cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-[#C2410C] hover:underline"
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </span>
    </Row>
  )
}

function Settings() {
  const navigate = useNavigate()
  const { user } = useRouteContext({ from: "/dashboard" })
  const hash = useRouterState({ select: (s) => s.location.hash })
  const tab: Tab = TABS.some((t) => t.id === hash) ? (hash as Tab) : "profile"
  const [conn, setConn] = useState<Connection | null>(null)
  const [room, setRoom] = useState<Allowance | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    fetch(`${API}/whatsapp/connection`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setConn).catch(() => {})
    fetch(`${API}/broadcasts/allowance`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setRoom).catch(() => {})
  }, [])

  const name = `${user.first_name ?? ""} ${user.last_name ?? ""}`.trim() || user.email
  const role = user.role_type ? user.role_type.charAt(0).toUpperCase() + user.role_type.slice(1).toLowerCase() : "—"
  const problem = conn && (!conn.connected ? "Not connected" : conn.configuration_error || (conn.sending_ready === false ? "Sending isn't ready" : ""))
  const short = problem && /expired/i.test(problem) ? "Access token expired" : problem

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
    <div className="flex flex-1 flex-col gap-5 px-6 pt-[26px] pb-6">
      <PageHeader title="Settings" subtitle="Your profile, WhatsApp connection and account." />

      <div className="flex w-full max-w-[720px] flex-col gap-4">
        <nav aria-label="Settings" className="flex w-fit gap-1 rounded-full bg-[#F0EFEB] p-1">
          {TABS.map((t) => (
            <Link
              key={t.id}
              to="/dashboard/settings"
              hash={t.id}
              aria-current={tab === t.id ? "page" : undefined}
              className={`rounded-full px-4 py-2 text-[14px] font-semibold no-underline ${tab === t.id ? "bg-white text-[#141414] shadow-[0_1px_2px_rgba(20,20,20,0.08)]" : "text-[#6E6E73] hover:text-[#141414]"}`}
            >
              {t.label}
            </Link>
          ))}
        </nav>

        <section className={`${card} px-6 py-5`}>
          {tab === "profile" && (
            <>
              <div className="flex items-center gap-4 pb-5">
                <Avatar name={name} size={56} />
                <div className="min-w-0">
                  <div className="truncate text-[18px] font-semibold">{name}</div>
                  <div className="truncate text-[14px] text-[#6E6E73]">{user.email}</div>
                </div>
              </div>
              <div className="border-t border-[#F1F1EF]">
                <Row label="First name">{user.first_name || "—"}</Row>
                <Row label="Last name">{user.last_name || "—"}</Row>
                <Row label="Email">{user.email}</Row>
                <Row label="Organization">{user.org_name || "—"}</Row>
                <Row label="Role">{role}</Row>
              </div>
              <p className="m-0 mt-3 flex items-center gap-2 text-[13px] text-[#6E6E73]">Editing your profile <Soon /></p>
            </>
          )}

          {tab === "whatsapp" &&
            (!conn ? (
              <p className="m-0 py-2 text-[14px] text-[#6E6E73]">Loading…</p>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <span className="flex items-center gap-2.5">
                    <span className={`size-2.5 rounded-full ${problem ? "bg-[#C0262D]" : "bg-[#22A04B]"}`} />
                    <span className="text-[16px] font-semibold">{problem ? short : "Ready to send"}</span>
                  </span>
                  {conn.source !== "environment" && (
                    <span className="flex gap-2">
                      <Link to="/onboarding" className={`${btn} bg-[#C2410C] text-white`}>{conn.connected ? "Update" : "Connect"}</Link>
                      {conn.connected && (
                        <button type="button" onClick={disconnect} disabled={busy} className={`${btn} border border-[#DADAD6] bg-white text-[#A12A2A]`}>
                          {busy ? "…" : "Disconnect"}
                        </button>
                      )}
                    </span>
                  )}
                </div>
                {problem && problem !== short && <p className="m-0 mt-2 text-[13px] leading-relaxed text-[#A12A2A]">{problem}</p>}

                {conn.connected && (
                  <>
                    <Heading>Number</Heading>
                    <Row label="Phone number">{conn.display_phone_number || "—"}</Row>
                    <Row label="Business name">{conn.verified_name || "—"}</Row>
                    <Row label="Phone number ID"><span className="font-mono text-[13px]">{conn.phone_number_id}</span></Row>
                    <Row label="Business Account ID"><span className="font-mono text-[13px]">{conn.waba_id}</span></Row>
                    <Row label="Access token"><span className="font-mono text-[13px]">{conn.token_hint}</span></Row>
                    <Row label="Daily limit">
                      {!room || !room.known ? "Unavailable" : room.unlimited ? "Unlimited" : `${room.used.toLocaleString()} of ${room.limit?.toLocaleString()} in 24h`}
                    </Row>
                  </>
                )}

                {conn.webhook_url && (
                  <>
                    <Heading>Webhook</Heading>
                    <CopyRow label="Callback URL" value={conn.webhook_url} />
                    {conn.webhook_verify_token && <CopyRow label="Verify token" value={conn.webhook_verify_token} />}
                  </>
                )}

                {conn.source === "environment" && (
                  <p className="m-0 mt-4 text-[13px] leading-relaxed text-[#6E6E73]">
                    Managed in <code className="font-mono">api/.env</code>. Change the <code className="font-mono">META_*</code> values there and restart the API.
                  </p>
                )}
              </>
            ))}

          {tab === "account" && (
            <>
              <Row label="Password"><Soon /></Row>
              <Row label="Team members"><Soon /></Row>
              <div className="mt-1 flex items-center justify-between gap-4 border-t border-[#F1F1EF] pt-4">
                <span className="text-[14px] text-[#6E6E73]">Sign out on this device</span>
                <button type="button" onClick={logout} className={`${btn} border-[1.5px] border-[#9A3412] bg-transparent text-[#9A3412]`}>Log out</button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  )
}
