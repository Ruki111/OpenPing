import { Link, createFileRoute, useNavigate, useRouteContext, useRouterState } from "@tanstack/react-router"
import { useEffect, useState } from "react"

import { resetAnalytics } from "@/lib/analytics"
import { API } from "@/lib/api"
import { Avatar, PageHeader, Skeleton, primaryBtn } from "@/components/op"

import { Badge, ICON, Icon, Panel, PanelHead, SettingRow, ghostBtn } from "./-parts"
import { DevicesSheet, devicesText, type Device } from "./-devices-sheet"
import { BusinessSheet, addressText, zoneLabel } from "./-business-sheet"
import { PasswordSheet } from "./-password-sheet"
import { ProfileSheet, phoneText } from "./-profile-sheet"
import { ApiPanel, TokensSheet, type ApiToken, type TokenScope } from "./-tokens-sheet"
import { WhatsAppSheet, problemOf, type Connection } from "./-whatsapp-sheet"

export const Route = createFileRoute("/dashboard/settings/")({ component: Settings })

type Allowance = { known: boolean; unlimited: boolean; limit: number | null; used: number }
const SHEETS = ["profile", "password", "devices", "business", "tokens"]
type Sheet = "profile" | "password" | "devices" | "business" | "tokens" | "whatsapp" | null

const joined = (iso?: string) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "")

function ago(iso: string) {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (minutes < 1) return "just now"
  const unit = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"} ago`
  if (minutes < 60) return unit(minutes, "minute")
  if (minutes < 60 * 24) return unit(Math.round(minutes / 60), "hour")
  if (minutes < 60 * 24 * 30) return unit(Math.round(minutes / (60 * 24)), "day")
  if (minutes < 60 * 24 * 365) return unit(Math.round(minutes / (60 * 24 * 30)), "month")
  return unit(Math.round(minutes / (60 * 24 * 365)), "year")
}

function Settings() {
  const navigate = useNavigate()
  const { user } = useRouteContext({ from: "/dashboard" })
  const [sheet, setSheet] = useState<Sheet>(null)
  const [conn, setConn] = useState<Connection | null>(null)
  const [room, setRoom] = useState<Allowance | null>(null)
  const [devices, setDevices] = useState<Device[] | null>(null)
  // A check that errored must not look like one still running.
  const [connFailed, setConnFailed] = useState(false)
  const [devicesFailed, setDevicesFailed] = useState(false)

  const loadConnection = () =>
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((c) => {
        setConnFailed(!c)
        if (c) setConn(c)
      })
      .catch(() => setConnFailed(true))

  const loadDevices = () =>
    fetch(`${API}/auth/sessions`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        setDevicesFailed(!d)
        if (d) setDevices(d.sessions)
      })
      .catch(() => setDevicesFailed(true))

  const [tokens, setTokens] = useState<ApiToken[] | null>(null)
  const [scopes, setScopes] = useState<TokenScope[]>([])
  const [tokensFailed, setTokensFailed] = useState(false)
  const loadTokens = () =>
    fetch(`${API}/auth/tokens`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        setTokensFailed(!d)
        if (!d) return
        setTokens(d.tokens)
        setScopes(d.scopes)
      })
      .catch(() => setTokensFailed(true))

  useEffect(() => {
    loadConnection()
    loadDevices()
    loadTokens()
    fetch(`${API}/broadcasts/allowance`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).then(setRoom).catch(() => {})
  }, [])

  // Other pages and the top-bar search link straight to a sheet (#password); #whatsapp waits for a connection to show.
  const hash = useRouterState({ select: (s) => s.location.hash })
  const linked = (hash === "whatsapp" ? conn?.connected : SHEETS.includes(hash)) ? hash : ""
  const [opened, setOpened] = useState("")
  if (linked !== opened) {
    setOpened(linked)
    if (linked) setSheet(linked as Sheet)
  }
  // Dropping the hash on close lets the same link open the sheet again.
  // The sheet needs a connection to show; without one the fix is to connect.
  useEffect(() => {
    if (hash === "whatsapp" && conn && !conn.connected) navigate({ to: "/onboarding" })
  }, [hash, conn, navigate])
  const close = () => {
    setSheet(null)
    if (hash) navigate({ to: "/dashboard/settings", hash: "", replace: true })
  }

  const name = `${user.first_name ?? ""} ${user.last_name ?? ""}`.trim() || user.email
  const org = user.org_name || "your business"
  const problem = problemOf(conn)
  const expired = !!problem && /expired/i.test(problem)
  const note = !conn ? (connFailed ? "Couldn’t check" : "Checking…") : problem ? (expired ? "Access token expired" : problem) : "Ready to send"
  const capped = !!room?.known && !room.unlimited && !!room.limit

  async function logout() {
    try {
      await fetch(`${API}/auth/logout`, { method: "POST", credentials: "include" })
    } finally {
      resetAnalytics()
      navigate({ to: "/login" })
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6 max-sm:px-4 max-sm:pt-5">
      <PageHeader title="Settings" subtitle={`Everything about you, ${org} and its WhatsApp connection, on one page.`}>
        <button type="button" onClick={() => setSheet("profile")} className={primaryBtn}>
          <span className="flex size-8 items-center justify-center rounded-full bg-white/18"><Icon d={ICON.pencil} size={15} width={2.1} /></span>
          Edit profile
        </button>
      </PageHeader>

      <div className="flex flex-wrap items-stretch gap-3.5">
        <Panel label="You" className="flex-[1.7_1_520px]">
          <div className="flex items-center gap-3.5 pb-3">
            <Avatar name={name} size={56} />
            <span className="flex min-w-0 flex-1 flex-col gap-[3px]">
              <span className="flex flex-wrap items-center gap-2">
                <span className="op-display truncate text-[22px] font-semibold tracking-[-0.02em]">{name}</span>
                <Badge tone="brand">Admin</Badge>
              </span>
              <span className="text-[13px] text-[var(--op-muted)]">{[user.org_name, user.created_at && `joined ${joined(user.created_at)}`].filter(Boolean).join(" · ")}</span>
            </span>
            <button type="button" onClick={() => setSheet("profile")} className={ghostBtn}>Edit</button>
          </div>
          <SettingRow icon={ICON.mail} title="Email" value={user.email} onClick={() => setSheet("profile")} />
          <SettingRow icon={ICON.phone} title="Phone" value={phoneText(user.phone) || "Not added"} onClick={() => setSheet("profile")} />
          <SettingRow
            icon={ICON.lock}
            title="Password"
            value={user.password_changed_at ? `Changed ${ago(user.password_changed_at)}` : "Set when you signed up"}
            action="Change"
            onClick={() => setSheet("password")}
          />
          <SettingRow
            icon={ICON.devices}
            title="Signed in on"
            value={devices ? `${devicesText(Math.max(devices.length, 1))} · including this one` : devicesFailed ? "Couldn’t check" : "Checking…"}
            action={devices && devices.length > 1 ? "Manage" : undefined}
            onClick={() => setSheet("devices")}
          />
        </Panel>

        <section aria-label="WhatsApp" className={`relative flex min-w-0 flex-[1_1_300px] flex-col gap-3 overflow-hidden rounded-[22px] px-[22px] py-5 text-white ${!conn || !problem ? "op-flame" : ""}`} style={conn && problem ? { background: "linear-gradient(150deg, #8A8A8E 0%, #57575B 100%)" } : undefined}>
          <div className="flex items-center justify-between">
            <span className="text-base font-semibold">WhatsApp</span>
            {conn?.connected ? (
              <button type="button" onClick={() => setSheet("whatsapp")} aria-label="WhatsApp connection details" className="flex size-9 cursor-pointer items-center justify-center rounded-full border-0 bg-white text-[#7C2D12]">
                <Icon d="M7 17 17 7M8 7h9v9" width={2} />
              </button>
            ) : (
              <Link to="/onboarding" aria-label="Connect WhatsApp" className="flex size-9 items-center justify-center rounded-full bg-white text-[#7C2D12]">
                <Icon d="M7 17 17 7M8 7h9v9" width={2} />
              </Link>
            )}
          </div>
          <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{!conn ? (connFailed ? "–" : <Skeleton className="my-[5px] h-10 w-24 bg-white/20!" />) : problem ? (expired ? "Expired" : "Off") : "Live"}</div>
          <div className="flex items-center gap-2 text-[13px] text-[#FFE6D5]">
            {conn?.connected && <span className="rounded-md border border-[rgba(255,230,213,0.6)] px-[5px] py-px text-[11px] font-bold">{problem ? "0/1" : "1/1"}</span>}
            {note}
          </div>
          <div className="mt-1 flex flex-col gap-1.5">
            <div className="flex justify-between text-xs text-[#FFE6D5]">
              <span>Daily limit used</span>
              <span className="tabular-nums">{!room?.known ? "Unavailable" : room.unlimited ? `${room.used.toLocaleString()} · no daily cap` : `${room.used.toLocaleString()} of ${room.limit?.toLocaleString()}`}</span>
            </div>
            {capped && (
              <span className="h-2 overflow-hidden rounded-full bg-white/22">
                <span className="block h-full rounded-full bg-white" style={{ width: `${Math.min(100, Math.round((100 * room!.used) / room!.limit!))}%` }} />
              </span>
            )}
          </div>
          <div className="flex-1" />
          {conn && problem && (
            conn.connected ? (
              <button type="button" onClick={() => setSheet("whatsapp")} className="flex min-h-11 cursor-pointer items-center justify-center rounded-full border-0 bg-white text-sm font-semibold text-[#7C2D12]">Fix connection</button>
            ) : (
              <Link to="/onboarding" className="flex min-h-11 items-center justify-center rounded-full bg-white text-sm font-semibold text-[#7C2D12] no-underline">Connect WhatsApp</Link>
            )
          )}
        </section>
      </div>

      <div className="flex flex-wrap items-stretch gap-3.5">
        <Panel label="Business" className="flex-[1.7_1_520px]">
          <PanelHead title="Business" sub="Keep it the same as on Meta, so verification goes smoothly.">
            <button type="button" onClick={() => setSheet("business")} className={ghostBtn}>Edit</button>
          </PanelHead>
          <SettingRow icon={ICON.store} title="Business name" value={user.org_name || "Not added"} />
          <SettingRow icon={ICON.globe} title="Website" value={user.org_website || "Not added"} />
          <SettingRow icon={ICON.pin} title="Address" value={addressText(user.address) || "Not added"} />
          <SettingRow icon={ICON.clock} title="Time zone" value={user.timezone ? zoneLabel(user.timezone) : "Not set"} />
        </Panel>

        <ApiPanel tokens={tokens} failed={tokensFailed} onOpen={() => setSheet("tokens")} />
      </div>

      <div className="flex flex-wrap items-stretch gap-3.5">
        <Panel label="Workspace" className="flex-[1.7_1_520px]">
          <PanelHead title="Workspace" sub="What OpenPing sends and receives through." />
          <SettingRow
            icon={ICON.wa}
            title="WhatsApp account"
            value={!conn ? (connFailed ? "Couldn’t check" : "Checking…") : conn.connected ? [conn.display_phone_number, conn.verified_name].filter(Boolean).join(" · ") || "Connected" : "Not connected"}
            badge={problem && conn?.connected ? <Badge tone="warn">{expired ? "Token expired" : "Needs fixing"}</Badge> : undefined}
            action={conn && !conn.connected ? "Connect" : undefined}
            onClick={() => (conn?.connected ? setSheet("whatsapp") : navigate({ to: "/onboarding" }))}
          />
        </Panel>
        <section aria-label="Account" className="flex min-w-0 flex-[1_1_300px] flex-col rounded-[22px] bg-[var(--op-chip)] px-[22px] pt-5 pb-2">
          <h2 className="m-0 pb-1.5 text-[17px] font-semibold tracking-[-0.01em]">Account</h2>
          <button type="button" onClick={logout} className="flex cursor-pointer items-center gap-3 border-0 border-t border-[var(--op-line-4)] bg-transparent py-2.5 text-left font-[inherit]">
            <span className="flex flex-1 flex-col gap-0.5">
              <span className="text-sm font-semibold text-[#D70015]">Log out</span>
              <span className="text-xs text-[var(--op-muted)]">Of this device only</span>
            </span>
          </button>
          <div className="flex items-center gap-3 border-t border-[var(--op-line-4)] py-2.5">
            <span className="flex flex-1 flex-col gap-0.5">
              <span className="text-sm font-semibold text-[var(--op-ink-2)]">Export everything</span>
              <span className="text-xs text-[var(--op-muted)]">Contacts, chats and campaigns as files</span>
            </span>
            <span className="rounded-md bg-[var(--op-card)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-ink-3)]">Soon</span>
          </div>
        </section>
      </div>

      {sheet === "profile" && <ProfileSheet user={user} onClose={close} />}
      {sheet === "password" && <PasswordSheet onClose={close} onChanged={loadDevices} />}
      {sheet === "business" && <BusinessSheet user={user} onClose={close} />}
      {sheet === "devices" && devices && <DevicesSheet devices={devices} onChanged={loadDevices} onClose={close} />}
      {sheet === "tokens" && tokens && <TokensSheet tokens={tokens} scopes={scopes} onChanged={loadTokens} onClose={close} />}
      {sheet === "whatsapp" && conn && <WhatsAppSheet conn={conn} onClose={close} onChanged={loadConnection} />}
    </div>
  )
}
