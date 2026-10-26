import { Link, createFileRoute, useNavigate, useRouteContext, useRouterState } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { Arrow, Avatar, PageHeader, Soon, card } from "@/components/op"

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
  can_manage?: boolean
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
    <div className="flex items-center justify-between gap-4 border-b border-[var(--op-line-2)] py-3.5">
      <span className="flex-none text-[14px] text-[var(--op-muted)]">{label}</span>
      <span className="min-w-0 truncate text-right text-[14px] font-medium">{children}</span>
    </div>
  )
}

function CardHead({ title, sub, children }: { title: string; sub: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--op-line-2)] pb-4">
      <div>
        <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">{title}</h2>
        <p className="m-0 mt-1 text-[13px] text-[var(--op-muted)]">{sub}</p>
      </div>
      {children}
    </div>
  )
}

function Heading({ children }: { children: React.ReactNode }) {
  return <h2 className="m-0 mt-6 mb-1 text-[13px] font-semibold text-[var(--op-muted)]">{children}</h2>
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

const field = "min-h-10 w-full rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-sm outline-none focus:border-[#E8A57E] focus:shadow-[0_0_0_4px_rgba(226,86,15,0.12)]"

function EditConnection({ conn, onDone }: { conn: Connection; onDone: (saved: boolean) => void }) {
  const [form, setForm] = useState({
    access_token: "",
    app_secret: "",
    waba_id: conn.waba_id ?? "",
    phone_number_id: conn.phone_number_id ?? "",
    webhook_verify_token: conn.webhook_verify_token ?? "",
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, [key]: e.target.value }))

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setError("")
    setSaving(true)
    try {
      const res = await fetch(`${API}/whatsapp/connection`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify(form),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save the connection"))
        return
      }
      toast.success("WhatsApp connection updated")
      onDone(true)
    } catch {
      setError("Could not reach the server")
    } finally {
      setSaving(false)
    }
  }

  const input = (key: keyof typeof form, label: string, extra: React.ComponentProps<"input"> & { hint?: string } = {}) => {
    const { hint, ...props } = extra
    return (
      <label className="flex flex-col gap-1.5 text-[13px] font-medium text-[var(--op-ink-2)]">
        {label}
        <input value={form[key]} onChange={set(key)} autoComplete="off" spellCheck={false} className={`${field} font-mono`} {...props} />
        {hint && <span className="text-[12px] font-normal text-[var(--op-muted)]">{hint}</span>}
      </label>
    )
  }

  return (
    <form onSubmit={save} className="mt-4 flex flex-col gap-4">
      <div className="grid gap-4 md:grid-cols-2">
        {input("access_token", "Access token", { type: "password", placeholder: `Leave blank to keep ${conn.token_hint ?? "the current one"}` })}
        {input("app_secret", "App secret", { type: "password", placeholder: "Leave blank to keep the current one" })}
        {input("waba_id", "Business Account ID", { required: true, inputMode: "numeric" })}
        {input("phone_number_id", "Phone number ID", { required: true, inputMode: "numeric" })}
        {input("webhook_verify_token", "Webhook verify token", { hint: "If you change this, paste the new one into Meta's webhook settings too." })}
      </div>
      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={saving} className={`${btn} bg-[#C2410C] text-white`}>{saving ? "Verifying with Meta…" : "Save"}</button>
        <button type="button" disabled={saving} onClick={() => onDone(false)} className={`${btn} border border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)]`}>Cancel</button>
      </div>
    </form>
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
  const [editing, setEditing] = useState(false)

  // Resolves false when the connection could not be read, so a caller can say so.
  const loadConnection = () =>
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then(async (r) => {
        if (!r.ok) return false
        setConn(await r.json())
        return true
      })
      .catch(() => false)

  useEffect(() => {
    loadConnection()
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
        setConn({ connected: false, source: conn?.source, can_manage: conn?.can_manage })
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

      <section aria-label="At a glance" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
        <Link to="/dashboard/settings" hash="profile" className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px] text-white no-underline">
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">Profile</span>
            <span className="flex size-9 items-center justify-center rounded-full bg-[var(--op-card)]"><Arrow light /></span>
          </div>
          <div className="flex items-center gap-3">
            <span className="rounded-full ring-2 ring-white/30"><Avatar name={name} size={44} /></span>
            <span className="min-w-0">
              <span className="op-display block truncate text-[22px] leading-tight font-semibold tracking-[-0.02em]">{name}</span>
              <span className="block truncate text-[13px] text-[var(--op-peach)]">{role} · {user.org_name || "—"}</span>
            </span>
          </div>
        </Link>
        <Link to="/dashboard/settings" hash="whatsapp" className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px] text-[var(--op-ink)] no-underline`}>
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">WhatsApp</span>
            <span className="flex size-9 items-center justify-center rounded-full border border-[var(--op-line-3)]"><Arrow /></span>
          </div>
          <div className={`op-display text-[40px] leading-none font-semibold tracking-[-0.04em] ${problem ? "text-[var(--op-bad)]" : ""}`}>
            {!conn ? "–" : problem ? (short === "Access token expired" ? "Expired" : "Off") : "Live"}
          </div>
          <div className="flex items-center gap-2 text-[13px] text-[var(--op-rust)]">
            <span className={`size-2 rounded-full ${!conn ? "bg-[var(--op-line-3)]" : problem ? "bg-[#C0262D]" : "bg-[#22A04B]"}`} />
            {!conn ? "Checking…" : problem ? short : "Ready to send"}
          </div>
        </Link>
        <div className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
          <span className="text-base font-semibold">Daily limit</span>
          <div className="op-display text-[40px] leading-none font-semibold tracking-[-0.04em]">
            {!room || !room.known ? "–" : room.unlimited ? "∞" : room.used.toLocaleString()}
          </div>
          <div className="text-[13px] text-[var(--op-rust)]">
            {!room || !room.known ? "Unavailable right now" : room.unlimited ? "No daily cap" : `of ${room.limit?.toLocaleString()} people in 24h`}
          </div>
        </div>
      </section>

      <div className="flex w-full flex-col gap-4">
        <nav aria-label="Settings" className="flex w-fit gap-1 rounded-full bg-[var(--op-field)] p-1">
          {TABS.map((t) => (
            <Link
              key={t.id}
              to="/dashboard/settings"
              hash={t.id}
              aria-current={tab === t.id ? "page" : undefined}
              className={`rounded-full px-4 py-2 text-[14px] font-semibold no-underline ${tab === t.id ? "bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_1px_2px_rgba(20,20,20,0.08)]" : "text-[var(--op-muted)] hover:text-[var(--op-ink)]"}`}
            >
              {t.label}
            </Link>
          ))}
        </nav>

        <section className={`${card} px-6 py-5 sm:px-7 sm:py-6`}>
          {tab === "profile" && (
            <>
              <CardHead title="Profile" sub="How you appear to your team.">
                <span className="flex items-center gap-2 text-[13px] text-[var(--op-muted)]">Editing <Soon /></span>
              </CardHead>
              <div className="grid gap-x-10 md:grid-cols-2">
                <Row label="First name">{user.first_name || "—"}</Row>
                <Row label="Last name">{user.last_name || "—"}</Row>
                <Row label="Email">{user.email}</Row>
                <Row label="Organization">{user.org_name || "—"}</Row>
                <Row label="Role">{role}</Row>
              </div>
            </>
          )}

          {tab === "whatsapp" &&
            (!conn ? (
              <p className="m-0 py-2 text-[14px] text-[var(--op-muted)]">Loading…</p>
            ) : (
              <>
                <CardHead title="WhatsApp connection" sub="The number OpenPing sends from, and where Meta posts updates.">
                  {conn.source !== "environment" && conn.can_manage && !editing && (
                    <span className="flex gap-2">
                      {conn.connected ? (
                        <button type="button" onClick={() => setEditing(true)} className={`${btn} bg-[#C2410C] text-white`}>Edit</button>
                      ) : (
                        <Link to="/onboarding" className={`${btn} bg-[#C2410C] text-white`}>Connect</Link>
                      )}
                      {conn.connected && (
                        <button type="button" onClick={disconnect} disabled={busy} className={`${btn} border border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-bad)]`}>
                          {busy ? "…" : "Disconnect"}
                        </button>
                      )}
                    </span>
                  )}
                </CardHead>
                {problem && !editing && <p className="m-0 mt-4 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] leading-relaxed text-[var(--op-bad)]">{problem}</p>}

                {editing && (
                  <EditConnection
                    conn={conn}
                    onDone={(saved) => {
                      setEditing(false)
                      if (saved) loadConnection().then((ok) => ok || toast.error("Saved, but the new details didn't load. Refresh the page to see them."))
                    }}
                  />
                )}

                {conn.connected && !editing && (
                  <>
                    <Heading>Number</Heading>
                    <div className="grid gap-x-10 md:grid-cols-2">
                    <Row label="Phone number">{conn.display_phone_number || "—"}</Row>
                    <Row label="Business name">{conn.verified_name || "—"}</Row>
                    <Row label="Phone number ID"><span className="font-mono text-[13px]">{conn.phone_number_id}</span></Row>
                    <Row label="Business Account ID"><span className="font-mono text-[13px]">{conn.waba_id}</span></Row>
                    <Row label="Access token"><span className="font-mono text-[13px]">{conn.token_hint}</span></Row>
                    <Row label="Daily limit">
                      {!room || !room.known ? "Unavailable" : room.unlimited ? "Unlimited" : `${room.used.toLocaleString()} of ${room.limit?.toLocaleString()} in 24h`}
                    </Row>
                    </div>
                  </>
                )}

                {conn.webhook_url && !editing && (
                  <>
                    <Heading>Webhook</Heading>
                    <CopyRow label="Callback URL" value={conn.webhook_url} />
                    {conn.webhook_verify_token && <CopyRow label="Verify token" value={conn.webhook_verify_token} />}
                  </>
                )}

                {conn.source === "environment" && (
                  <p className="m-0 mt-4 text-[13px] leading-relaxed text-[var(--op-muted)]">
                    Managed in <code className="font-mono">api/.env</code>. Change the <code className="font-mono">META_*</code> values there and restart the API.
                  </p>
                )}
              </>
            ))}

          {tab === "account" && (
            <>
              <CardHead title="Account" sub="Sign-in and the people in your workspace." />
              <Row label="Password"><Soon /></Row>
              <Row label="Team members"><Soon /></Row>
              <div className="flex items-center justify-between gap-4 pt-4">
                <span className="text-[14px] text-[var(--op-muted)]">Sign out on this device</span>
                <button type="button" onClick={logout} className={`${btn} border-[1.5px] border-[var(--op-rust)] bg-transparent text-[var(--op-rust)]`}>Log out</button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  )
}
