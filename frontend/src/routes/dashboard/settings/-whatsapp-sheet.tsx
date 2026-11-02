import { useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { FormCard, ICON, Icon, Sheet, field, ghostBtn, sheetCancelBtn } from "./-parts"

export type Connection = {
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

const mono = "font-mono text-xs"

function CopyRow({ label, where, value, shown = true, onToggle }: { label: string; where: string; value: string; shown?: boolean; onToggle?: () => void }) {
  const copy = () => navigator.clipboard.writeText(value).then(() => toast.success(`Copied ${label.toLowerCase()}.`), () => toast.error("Couldn’t copy. Select it and copy by hand."))
  return (
    <div className="flex flex-col gap-1.5 border-b border-[var(--op-line-2)] py-2.5 last:border-b-0">
      <span className="flex justify-between gap-2"><span className="text-[13px] font-semibold">{label}</span><span className="text-[11px] text-[var(--op-muted)]">{where}</span></span>
      <span className="flex items-center gap-1.5">
        <span className={`min-w-0 flex-1 truncate rounded-[10px] bg-[var(--op-chip)] px-2.5 py-2 text-[var(--op-ink-2)] ${mono}`}>{shown ? value : "••••••••••••"}</span>
        {onToggle && <button type="button" onClick={onToggle} className={ghostBtn}>{shown ? "Hide" : "Show"}</button>}
        <button type="button" onClick={copy} aria-label={`Copy ${label.toLowerCase()}`} className={ghostBtn}>Copy</button>
      </span>
    </div>
  )
}

export function WhatsAppSheet({ conn, onClose, onChanged }: { conn: Connection; onClose: () => void; onChanged: () => void }) {
  const [showVerify, setShowVerify] = useState(false)
  const [editing, setEditing] = useState(false)
  const [token, setToken] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const fromServerConfig = conn.source === "environment"
  const tokenOk = token.trim().length >= 20

  async function saveToken() {
    if (!tokenOk || busy) return
    setError("")
    setBusy(true)
    try {
      const res = await fetch(`${API}/whatsapp/connection`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          access_token: token.trim(),
          waba_id: conn.waba_id,
          phone_number_id: conn.phone_number_id,
          webhook_verify_token: conn.webhook_verify_token,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save the access token"))
        return
      }
      toast.success("Checked with Meta. WhatsApp now uses the new token.")
      setEditing(false)
      setToken("")
      onChanged()
    } catch {
      setError("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  async function disconnect() {
    if (!(await confirmAction("Disconnect WhatsApp?", "It stops sending and receiving in OpenPing. Past chats and contacts stay, and you can connect it again any time.", "Disconnect", { danger: true }))) return
    setBusy(true)
    try {
      const res = await fetch(`${API}/whatsapp/connection`, { method: "DELETE", credentials: "include" })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        toast.error(formatError(data.detail, "Could not disconnect"))
        return
      }
      toast.success("WhatsApp was disconnected.")
      onChanged()
      onClose()
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet
      title="Developer details"
      sub="For developers, or when Meta asks for them. Most people never need this."
      onRequestClose={onClose}
      footer={<button type="button" onClick={onClose} className={sheetCancelBtn}>Done</button>}
    >
      {fromServerConfig && (
        <div className="flex items-start gap-2.5 rounded-[14px] bg-[var(--op-chip)] px-3.5 py-3 text-xs leading-normal text-[var(--op-ink-2)]">
          <span className="mt-px text-[var(--op-ink-3)]"><Icon d={ICON.padlock} size={15} width={1.8} /></span>
          <span>These come from your server config, so they can’t be changed here.</span>
        </div>
      )}
      <FormCard className="py-1">
        <CopyRow label="Phone number ID" where="From Meta" value={conn.phone_number_id ?? ""} />
        <CopyRow label="Business account ID" where={conn.verified_name || "From Meta"} value={conn.waba_id ?? ""} />
        <div className="flex flex-col gap-1.5 border-b border-[var(--op-line-2)] py-2.5">
          <span className="flex justify-between gap-2"><span className="text-[13px] font-semibold">Access token</span><span className="text-[11px] text-[var(--op-muted)]">Stored encrypted</span></span>
          <span className={`truncate rounded-[10px] bg-[var(--op-chip)] px-2.5 py-2 text-[var(--op-ink-2)] ${mono}`}>{conn.token_hint}</span>
        </div>
        {conn.webhook_url && <CopyRow label="Webhook URL" where="Paste into Meta" value={conn.webhook_url} />}
        {conn.webhook_verify_token && <CopyRow label="Verify token" where="Paste into Meta" value={conn.webhook_verify_token} shown={showVerify} onToggle={() => setShowVerify((v) => !v)} />}
      </FormCard>

      {editing && (
        <FormCard className="flex flex-col gap-2.5">
          <label className="flex flex-col gap-1.5">
            <span className="text-xs font-semibold text-[var(--op-ink-2)]">New access token</span>
            <input type="password" value={token} onChange={(e) => setToken(e.target.value.slice(0, 300))} placeholder="EAAG…" autoComplete="off" spellCheck={false} className={`${field} font-mono !text-[13px]`} />
            <span className={`text-xs ${token && !tokenOk ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>
              {token && !tokenOk ? "That looks too short for a Meta token." : "A permanent token from a system user in Meta Business Settings."}
            </span>
          </label>
          {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-xs text-[var(--op-bad)]">{error}</p>}
          <div className="flex justify-end gap-2.5">
            <button type="button" onClick={() => { setEditing(false); setToken(""); setError("") }} className="min-h-[38px] cursor-pointer rounded-full border-0 bg-[var(--op-field)] px-4 text-[13px] font-semibold text-[var(--op-ink)]">Cancel</button>
            <button type="button" onClick={saveToken} disabled={!tokenOk || busy} className={`min-h-[38px] rounded-full border-0 px-4 text-[13px] font-semibold ${tokenOk ? "cursor-pointer bg-[#C2410C] text-white" : "cursor-not-allowed bg-[var(--op-field)] text-[#AEAEB2]"}`}>
              {busy ? "Checking with Meta…" : "Check and save"}
            </button>
          </div>
        </FormCard>
      )}

      {!fromServerConfig && (
        <div className="flex flex-wrap items-center gap-2.5">
          {!editing && <button type="button" onClick={() => setEditing(true)} className={ghostBtn}>Replace access token</button>}
          <span className="flex-1" />
          <button type="button" onClick={disconnect} disabled={busy} className="min-h-8 cursor-pointer border-0 bg-transparent px-1 text-[13px] font-semibold text-[#D70015] disabled:opacity-50">Disconnect this number</button>
        </div>
      )}
    </Sheet>
  )
}
