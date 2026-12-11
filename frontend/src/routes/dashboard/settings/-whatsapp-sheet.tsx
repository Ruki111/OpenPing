import { useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { Badge, Field, FormCard, ICON, Icon, Sheet, SheetSave, field, ghostBtn, sheetCancelBtn } from "./-parts"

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

// What is wrong with the connection, in words; empty when it is working.
export const problemOf = (conn: Connection | null) =>
  conn && (!conn.connected ? "Not connected" : conn.configuration_error || (conn.sending_ready === false ? "Sending isn't ready" : ""))

const mono = "font-mono text-xs"
const secretField = `${field} font-mono !text-[13px]`
const isId = (value: string) => /^\d+$/.test(value.trim())

export function CopyRow({ label, where, value, shown = true, onToggle }: { label: string; where: string; value: string; shown?: boolean; onToggle?: () => void }) {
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
  const fromServerConfig = conn.source === "environment"
  const start = { waba: conn.waba_id ?? "", phone: conn.phone_number_id ?? "" }
  const [draft, setDraft] = useState({ ...start, secret: "", token: "" })
  const [showVerify, setShowVerify] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const set = (key: keyof typeof draft) => (e: React.ChangeEvent<HTMLInputElement>) => setDraft((d) => ({ ...d, [key]: e.target.value.slice(0, 300) }))

  const problem = problemOf(conn)
  const phoneOk = isId(draft.phone)
  const wabaOk = isId(draft.waba)
  const secretOk = draft.secret.trim() === "" || draft.secret.trim().length >= 16
  const tokenOk = draft.token.trim() === "" || draft.token.trim().length >= 20
  const valid = phoneOk && wabaOk && secretOk && tokenOk
  const dirty = draft.waba.trim() !== start.waba || draft.phone.trim() !== start.phone || draft.secret.trim() !== "" || draft.token.trim() !== ""

  async function close() {
    if (!dirty || (await confirmAction("Discard your changes?", "You made changes but didn’t save them.", "Discard", { cancel: "Keep editing" }))) onClose()
  }

  async function save() {
    if (!dirty || !valid || busy) return
    setError("")
    setBusy(true)
    try {
      const res = await fetch(`${API}/whatsapp/connection`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          waba_id: draft.waba.trim(),
          phone_number_id: draft.phone.trim(),
          access_token: draft.token.trim(),
          app_secret: draft.secret.trim(),
          webhook_verify_token: conn.webhook_verify_token,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save your WhatsApp details"))
        return
      }
      toast.success("Checked with Meta and saved.")
      onChanged()
      onClose()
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
      title="WhatsApp account"
      sub="The number OpenPing sends from and receives on."
      onRequestClose={close}
      onEnter={save}
      footer={
        fromServerConfig ? (
          <button type="button" onClick={onClose} className={sheetCancelBtn}>Done</button>
        ) : (
          <>
            <button type="button" onClick={close} className={sheetCancelBtn}>Cancel</button>
            <SheetSave enabled={dirty && valid} busy={busy} onClick={save}>{busy ? "Checking with Meta…" : "Save changes"}</SheetSave>
          </>
        )
      }
    >
      <div className="flex items-center gap-3">
        <span className="flex size-10 flex-none items-center justify-center rounded-xl bg-[var(--op-peach-2)] text-[#C2410C]"><Icon d={ICON.wa} size={19} /></span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="truncate text-[15px] font-semibold">{conn.display_phone_number || "WhatsApp number"}</span>
          <span className="truncate text-xs text-[var(--op-muted)]">{conn.verified_name || "Connected through Meta"}</span>
        </span>
        <Badge tone={problem ? "warn" : "ok"}>{problem ? "Needs attention" : "Live"}</Badge>
      </div>
      {problem && <p role="status" className="m-0 rounded-2xl bg-[var(--op-warn-bg)] px-4 py-3 text-[13px] text-[var(--op-warn)]">{problem}</p>}

      {fromServerConfig ? (
        <>
          <div className="flex items-start gap-2.5 rounded-[14px] bg-[var(--op-chip)] px-3.5 py-3 text-xs leading-normal text-[var(--op-ink-2)]">
            <span className="mt-px text-[var(--op-ink-3)]"><Icon d={ICON.padlock} size={15} width={1.8} /></span>
            <span>These come from your server config, so they can’t be changed here.</span>
          </div>
          <FormCard className="py-1">
            <CopyRow label="Phone number ID" where="From Meta" value={conn.phone_number_id ?? ""} />
            <CopyRow label="Business account ID" where="From Meta" value={conn.waba_id ?? ""} />
            <div className="flex flex-col gap-1.5 py-2.5">
              <span className="flex justify-between gap-2"><span className="text-[13px] font-semibold">Access token</span><span className="text-[11px] text-[var(--op-muted)]">Kept private</span></span>
              <span className={`truncate rounded-[10px] bg-[var(--op-chip)] px-2.5 py-2 text-[var(--op-ink-2)] ${mono}`}>{conn.token_hint}</span>
            </div>
          </FormCard>
        </>
      ) : (
        <FormCard className="flex flex-col gap-3">
          <Field label="Phone number ID" hint={phoneOk ? "From Meta’s WhatsApp dashboard, under API setup." : "Use the numeric ID from Meta, digits only."} bad={!phoneOk}>
            <input value={draft.phone} onChange={set("phone")} inputMode="numeric" autoComplete="off" spellCheck={false} aria-invalid={!phoneOk} className={secretField} />
          </Field>
          <Field label="Business account ID" hint={wabaOk ? "Also called the WhatsApp Business Account ID." : "Use the numeric ID from Meta, digits only."} bad={!wabaOk}>
            <input value={draft.waba} onChange={set("waba")} inputMode="numeric" autoComplete="off" spellCheck={false} aria-invalid={!wabaOk} className={secretField} />
          </Field>
          <Field label="App secret" hint={secretOk ? "Saved and hidden. Leave blank to keep it." : "That looks too short for an app secret."} bad={!secretOk}>
            <input type="password" value={draft.secret} onChange={set("secret")} placeholder="••••••••••••••••" autoComplete="off" spellCheck={false} aria-invalid={!secretOk} className={secretField} />
          </Field>
          <Field label="Access token" hint={tokenOk ? `Saved as ${conn.token_hint}. Leave blank to keep it, or paste a permanent token from a system user in Meta Business Settings.` : "That looks too short for a Meta token."} bad={!tokenOk}>
            <input type="password" value={draft.token} onChange={set("token")} placeholder="EAAG…" autoComplete="off" spellCheck={false} aria-invalid={!tokenOk} className={secretField} />
          </Field>
        </FormCard>
      )}

      {(conn.webhook_url || conn.webhook_verify_token) && (
        <FormCard className="py-1">
          {conn.webhook_url && <CopyRow label="Webhook URL" where="Paste into Meta" value={conn.webhook_url} />}
          {conn.webhook_verify_token && <CopyRow label="Verify token" where="Paste into Meta" value={conn.webhook_verify_token} shown={showVerify} onToggle={() => setShowVerify((v) => !v)} />}
        </FormCard>
      )}

      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}

      {!fromServerConfig && (
        <button type="button" onClick={disconnect} disabled={busy} className="min-h-8 cursor-pointer self-start border-0 bg-transparent px-1 text-[13px] font-semibold text-[#D70015] disabled:opacity-50">Disconnect this number</button>
      )}
    </Sheet>
  )
}
