import { useRouter } from "@tanstack/react-router"
import { useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { Field, FormCard, Sheet, SheetSave, field, ghostBtn, sheetCancelBtn } from "./-parts"

const MIN = 8

const strength = (p: string) => (!p ? 0 : Number(p.length >= 8) + Number(p.length >= 12) + Number(/[A-Z]/.test(p) && /[a-z]/.test(p)) + Number(/[0-9\W]/.test(p)))
const BAR = ["#E0A100", "#E0A100", "#E2560F", "#22A04B"]
const WORD = ["", "Weak", "Okay", "Good", "Strong"]

export function PasswordSheet({ onClose, onChanged }: { onClose: () => void; onChanged?: () => void }) {
  const router = useRouter()
  const [current, setCurrent] = useState("")
  const [next, setNext] = useState("")
  const [again, setAgain] = useState("")
  const [saving, setSaving] = useState(false)
  const [shown, setShown] = useState(false)
  const type = shown ? "text" : "password"
  const [wrongCurrent, setWrongCurrent] = useState("")
  const [error, setError] = useState("")

  const score = strength(next)
  const mismatch = again !== "" && again !== next
  const tooShort = next !== "" && next.length < MIN
  const reused = next !== "" && next === current
  const ready = current !== "" && next.length >= MIN && again === next && next !== current
  const dirty = current !== "" || next !== "" || again !== ""
  const bad = mismatch || tooShort || reused

  const hint = mismatch
    ? "The two new passwords don’t match."
    : tooShort
      ? `Use at least ${MIN} characters.`
      : reused
        ? "Pick a password you haven’t used here."
        : next
          ? `${WORD[score]} password.`
          : "Your other devices will be signed out. API tokens keep working until you revoke them."

  async function close() {
    if (!dirty || (await confirmAction("Discard your changes?", "You made changes but didn’t save them.", "Discard", { cancel: "Keep editing" }))) onClose()
  }

  async function save() {
    if (!ready || saving) return
    setWrongCurrent("")
    setError("")
    setSaving(true)
    try {
      const res = await fetch(`${API}/auth/change-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ current_password: current, new_password: next }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        const message = formatError(data.detail, "Could not change your password")
        if (/current password/i.test(message)) setWrongCurrent(message)
        else setError(message)
        return
      }
      toast.success("Password changed.")
      await router.invalidate()
      onChanged?.()
      onClose()
    } catch {
      setError("Could not reach the server")
    } finally {
      setSaving(false)
    }
  }

  return (
    <Sheet
      title="Change password"
      sub="Use one you don’t use anywhere else."
      onRequestClose={close}
      onEnter={save}
      footer={
        <>
          <button type="button" onClick={close} className={sheetCancelBtn}>Cancel</button>
          <SheetSave enabled={ready} busy={saving} onClick={save}>{saving ? "Changing…" : "Change password"}</SheetSave>
        </>
      }
    >
      <FormCard className="flex flex-col gap-3">
        <Field label="Current password" hint={wrongCurrent} bad>
          <input
            type={type}
            value={current}
            onChange={(e) => { setCurrent(e.target.value); setWrongCurrent("") }}
            autoComplete="current-password"
            aria-invalid={!!wrongCurrent}
            className={field}
          />
        </Field>
        <Field label="New password">
          <input type={type} value={next} onChange={(e) => setNext(e.target.value)} placeholder={`At least ${MIN} characters`} autoComplete="new-password" aria-invalid={tooShort || reused} className={field} />
        </Field>
        <span aria-hidden="true" className="flex gap-1">
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className="h-1.5 flex-1 rounded-full" style={{ background: i < score ? BAR[score - 1] : "var(--op-field)" }} />
          ))}
        </span>
        <Field label="Type it again">
          <input type={type} value={again} onChange={(e) => setAgain(e.target.value)} autoComplete="new-password" aria-invalid={mismatch} className={field} />
        </Field>
        <span className="flex items-center justify-between gap-3">
          <span role="status" className={`text-xs ${bad ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>{hint}</span>
          <button type="button" onClick={() => setShown((v) => !v)} aria-pressed={shown} className={ghostBtn}>{shown ? "Hide" : "Show"}</button>
        </span>
      </FormCard>
      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
    </Sheet>
  )
}
