import { useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { Checkbox } from "@/components/ui/checkbox"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { CopyRow } from "./-whatsapp-sheet"
import { Field, FormCard, Icon, Panel, PanelHead, SettingRow, Sheet, SheetSave, field, ghostBtn, sheetCancelBtn } from "./-parts"

export type ApiToken = {
  id: string
  name: string
  hint: string
  scopes: string[]
  expires_at: string | null
  last_used_at: string | null
  created_at: string
}

export type TokenScope = { key: string; label: string; description: string }

export const SDKS = ["Python", "TypeScript", "Rust", "Go", "PHP"]

const KEY = "M7.5 10a5.5 5.5 0 1 1 0 11 5.5 5.5 0 0 1 0-11zM11.4 11.6 21 2M15.5 7.5l3 3L22 7l-3-3"

const EXPIRY = [
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
  { days: 365, label: "1 year" },
  { days: null, label: "Never" },
]

const day = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })
const expired = (t: ApiToken) => !!t.expires_at && new Date(t.expires_at).getTime() <= Date.now()
export const tokensText = (tokens: ApiToken[]) => {
  const live = tokens.filter((t) => !expired(t)).length
  return live ? `${live} active · create or revoke` : "None yet · create one"
}

function SdkChips() {
  return (
    <span className="flex flex-wrap gap-1.5">
      {SDKS.map((sdk) => (
        <span key={sdk} className="rounded-md bg-[var(--op-chip)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-ink-2)] shadow-[inset_0_0_0_1px_var(--op-line-4)]">{sdk}</span>
      ))}
    </span>
  )
}

// The narrow card beside Business: what the SDKs are and how many tokens exist.
export function ApiPanel({ tokens, failed, onOpen }: { tokens: ApiToken[] | null; failed: boolean; onOpen: () => void }) {
  return (
    <Panel label="API and SDKs" className="flex-[1_1_300px]">
      <PanelHead title="API and SDKs" sub="Send messages and manage contacts from your own code." />
      <div className="flex flex-col gap-2 border-t border-[var(--op-line-2)] py-3">
        <span className="text-xs text-[var(--op-muted)]">Official SDKs</span>
        <SdkChips />
      </div>
      <SettingRow
        stack
        icon={KEY}
        title="Personal access tokens"
        value={tokens ? tokensText(tokens) : failed ? "Couldn’t check" : "Checking…"}
        onClick={onOpen}
      />
      <span className="flex-1" />
      <p className="m-0 border-t border-[var(--op-line-2)] py-3 text-xs leading-[1.45] text-[var(--op-muted)]">A token acts as you, within the access you give it. Keep it as secret as your password.</p>
    </Panel>
  )
}

export function TokensSheet({ tokens, scopes, onChanged, onClose }: { tokens: ApiToken[]; scopes: TokenScope[]; onChanged: () => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState("")
  const [picked, setPicked] = useState<string[]>([])
  const [days, setDays] = useState<number | null>(90)
  const [busy, setBusy] = useState<string | null>(null)
  // The new token, shown this once: the server keeps only its hash.
  const [made, setMade] = useState<{ name: string; token: string } | null>(null)
  const [error, setError] = useState("")
  const ready = name.trim().length > 0 && picked.length > 0
  const label = (key: string) => scopes.find((s) => s.key === key)?.label ?? key

  async function close() {
    if (!made || (await confirmAction("Copied your token?", "You won’t be able to see it again after closing this.", "Close", { cancel: "Go back" }))) onClose()
  }

  async function create() {
    if (!ready || busy) return
    setError("")
    setBusy("create")
    try {
      const res = await fetch(`${API}/auth/tokens`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ name: name.trim(), scopes: picked, expires_in_days: days }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not create the token"))
        return
      }
      setMade({ name: data.name, token: data.token })
      setName("")
      setPicked([])
      await onChanged()
    } catch {
      setError("Could not reach the server")
    } finally {
      setBusy(null)
    }
  }

  async function revoke(t: ApiToken) {
    if (!(await confirmAction(`Revoke ${t.name}?`, "Anything using this token stops working right away. This can’t be undone.", "Revoke", { danger: true }))) return
    setBusy(t.id)
    try {
      const res = await fetch(`${API}/auth/tokens/${t.id}`, { method: "DELETE", credentials: "include" })
      // 404: already revoked, which is what was asked for.
      if (!res.ok && res.status !== 404) {
        const data = await res.json().catch(() => ({}))
        toast.error(formatError(data.detail, "Could not revoke the token"))
        return
      }
      toast.success(`Revoked ${t.name}.`)
      if (made && t.hint && made.token.startsWith(t.hint)) setMade(null)
      await onChanged()
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(null)
    }
  }

  return (
    <Sheet
      title="Personal access tokens"
      sub="A token lets your code act as you, within the access you give it. Keep it secret, like a password."
      onRequestClose={close}
      onEnter={create}
      footer={
        <>
          <button type="button" onClick={close} className={sheetCancelBtn}>Done</button>
          <SheetSave enabled={ready} busy={busy === "create"} onClick={create}>{busy === "create" ? "Creating…" : "Create token"}</SheetSave>
        </>
      }
    >
      {made && (
        <div className="flex flex-col gap-2 rounded-2xl bg-[var(--op-ok-bg)] px-4 py-3 shadow-[inset_0_0_0_1px_var(--op-ok-line)]">
          <span className="text-[13px] font-semibold text-[var(--op-ok)]">Copy your “{made.name}” token now. You won’t see it again.</span>
          <FormCard className="py-1"><CopyRow label="Token" where="Shown once" value={made.token} /></FormCard>
        </div>
      )}

      <FormCard className="grid grid-cols-2 gap-3">
        <Field label="Name" hint="What it’s for, so you know which to revoke later." span2>
          <input value={name} onChange={(e) => setName(e.target.value.slice(0, 100))} placeholder="e.g. Order updates" autoComplete="off" className={field} />
        </Field>
        <div role="group" aria-label="Access" className="col-span-2 flex flex-col gap-1.5">
          <span className="text-xs font-semibold text-[var(--op-ink-2)]">Access</span>
          {scopes.map((s) => (
            <label key={s.key} className="flex cursor-pointer items-start gap-2.5 py-1">
              <Checkbox
                className="mt-0.5"
                checked={picked.includes(s.key)}
                onCheckedChange={(on) => setPicked((now) => (on ? [...now, s.key] : now.filter((k) => k !== s.key)))}
              />
              <span className="flex min-w-0 flex-col">
                <span className="text-[13px] font-semibold">{s.label}</span>
                <span className="text-xs leading-[1.45] text-[var(--op-muted)]">{s.description}</span>
              </span>
            </label>
          ))}
        </div>
        <Field label="Expires" span2>
          <div role="radiogroup" aria-label="Expires" className="flex flex-wrap self-start rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]">
            {EXPIRY.map((o) => (
              <button
                key={o.label}
                type="button"
                role="radio"
                aria-checked={days === o.days}
                onClick={() => setDays(o.days)}
                className={`min-h-8 cursor-pointer rounded-full border-0 px-3 text-xs font-semibold whitespace-nowrap text-[var(--op-ink)] ${days === o.days ? "bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent"}`}
              >
                {o.label}
              </button>
            ))}
          </div>
        </Field>
        {error && <p role="alert" className="col-span-2 m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
      </FormCard>

      {tokens.length > 0 && (
        <ul className="m-0 flex list-none flex-col rounded-2xl bg-[var(--op-card)] px-4 py-1 shadow-[inset_0_0_0_1px_var(--op-line)]">
          {tokens.map((t) => (
            <li key={t.id} className="flex items-center gap-3 border-b border-[var(--op-line-2)] py-2.5 last:border-b-0">
              <span className="flex size-9 flex-none items-center justify-center rounded-xl bg-[var(--op-chip)] text-[var(--op-ink-2)]">
                <Icon d={KEY} size={17} width={1.8} />
              </span>
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="truncate text-sm font-semibold">{t.name}</span>
                <span className="text-xs leading-[1.45] text-[var(--op-muted)]">
                  <span className="font-mono">{t.hint}…</span>
                  {" · "}{t.last_used_at ? `used ${day(t.last_used_at)}` : "never used"}
                  {" · "}{!t.expires_at ? "never expires" : expired(t) ? "expired" : `expires ${day(t.expires_at)}`}
                </span>
                <span className="text-xs leading-[1.45] text-[var(--op-muted)]">{t.scopes.map(label).join(", ") || "No access"}</span>
              </span>
              <button type="button" disabled={busy !== null} onClick={() => revoke(t)} className={ghostBtn}>Revoke</button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-col gap-2">
        <span className="text-xs font-semibold text-[var(--op-ink-2)]">Use it with any of our SDKs</span>
        <SdkChips />
        <span className="text-xs leading-[1.45] text-[var(--op-muted)]">
          Or call the API yourself with the header <code className="rounded bg-[var(--op-chip)] px-1 font-mono">Authorization: Bearer op_pat_…</code>. A token can do only what you pick above. Changing your password doesn’t revoke it; revoke it here.
        </span>
      </div>
    </Sheet>
  )
}
