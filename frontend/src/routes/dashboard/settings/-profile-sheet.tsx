import { useRouter } from "@tanstack/react-router"
import { useState } from "react"
import { toast } from "sonner"

import { Avatar, confirmAction } from "@/components/op"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import type { MeUser } from "@/lib/auth"

import { Badge, Field, FormCard, Sheet, SheetSave, field, sheetCancelBtn } from "./-parts"

// Signup took the number as free text; drop what PHONE rejects ("(555)") so a name-only save still validates.
export const phoneText = (phone: MeUser["phone"]) =>
  phone ? `+${phone.country_code.replace(/^\+/, "")} ${phone.number.replace(/[^\d\s.-]/g, " ").split(/\s+/).filter(Boolean).join(" ")}` : ""

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const PHONE = /^\+\d{1,3}[\s.-]+\d[\d\s.-]*$/
const phoneOk = (value: string) => PHONE.test(value.trim()) && value.replace(/\D/g, "").length >= 7 && value.replace(/\D/g, "").length <= 15

export function ProfileSheet({ user, onClose }: { user: MeUser; onClose: () => void }) {
  const router = useRouter()
  // Prefill a waiting change so saving a name or phone keeps that confirmation alive.
  const start = { first: user.first_name ?? "", last: user.last_name ?? "", email: user.pending_email ?? user.email, phone: phoneText(user.phone) }
  const [draft, setDraft] = useState(start)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const set = (key: keyof typeof start) => (e: React.ChangeEvent<HTMLInputElement>) => setDraft((d) => ({ ...d, [key]: e.target.value.slice(0, 120) }))

  const name = `${draft.first} ${draft.last}`.trim() || user.email
  const dirty = (Object.keys(start) as (keyof typeof start)[]).some((k) => draft[k].trim() !== start[k])
  const email = draft.email.trim()
  const emailOk = EMAIL.test(email)
  const emailChanged = email !== user.email
  const waiting = !!user.pending_email && email === user.pending_email
  const cancelling = !!user.pending_email && email === user.email
  const needsConfirm = user.email_change_needs_confirmation !== false
  const valid = draft.first.trim() !== "" && emailOk && phoneOk(draft.phone)

  async function close() {
    if (!dirty || (await confirmAction("Discard your changes?", "You made changes but didn’t save them.", "Discard", { cancel: "Keep editing" }))) onClose()
  }

  async function save() {
    if (!dirty || !valid || saving) return
    setError("")
    setSaving(true)
    try {
      const res = await fetch(`${API}/auth/me`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ first_name: draft.first, last_name: draft.last, email, phone: draft.phone }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save your profile"))
        return
      }
      toast.success(
        data.pending_email && data.pending_email !== user.pending_email
          ? `Saved. Check ${data.pending_email} for a link to confirm it.`
          : user.pending_email && !data.pending_email
            ? "Email change cancelled."
            : "Profile saved.",
      )
      await router.invalidate()
      onClose()
    } catch {
      setError("Could not reach the server")
    } finally {
      setSaving(false)
    }
  }

  const badge = !emailOk
    ? null
    : waiting || (emailChanged && needsConfirm)
      ? <Badge tone="warn">{waiting ? "Check your inbox" : "Will need verifying"}</Badge>
      : !emailChanged && user.email_verified
        ? <Badge tone="ok">Verified</Badge>
        : null
  const emailHint = !emailOk
    ? "Enter an email like name@business.com"
    : waiting
      ? `Waiting for a confirmation at this address. Change it back to ${user.email} to cancel.`
      : cancelling
        ? "This cancels the waiting confirmation and keeps your current sign-in address."
        : emailChanged
          ? needsConfirm
            ? "We’ll email a link to the new address. You keep signing in with the old one until you click it."
            : "You’ll sign in with this from now on."
          : "You sign in with this."

  return (
    <Sheet
      title="Edit profile"
      sub="How you appear to your team in the inbox and activity."
      onRequestClose={close}
      footer={
        <>
          <button type="button" onClick={close} className={sheetCancelBtn}>Cancel</button>
          <SheetSave enabled={dirty && valid} busy={saving} onClick={save}>{saving ? "Saving…" : "Save changes"}</SheetSave>
        </>
      }
    >
      <div className="flex items-center gap-3.5">
        <Avatar name={name} size={56} />
        <span className="min-w-0">
          <span className="block truncate text-[15px] font-semibold">{name}</span>
          <span className="block truncate text-xs text-[var(--op-muted)]">{user.org_name}</span>
        </span>
      </div>
      <FormCard className="grid grid-cols-2 gap-3">
        <Field label="First name">
          <input value={draft.first} onChange={set("first")} autoComplete="given-name" aria-invalid={draft.first.trim() === ""} className={field} />
        </Field>
        <Field label="Last name">
          <input value={draft.last} onChange={set("last")} autoComplete="family-name" className={field} />
        </Field>
        <Field label="Email" span2 badge={badge} hint={emailHint} bad={!emailOk}>
          <input type="email" value={draft.email} onChange={set("email")} autoComplete="email" aria-invalid={!emailOk} className={field} />
        </Field>
        <Field
          label="Phone"
          span2
          hint={phoneOk(draft.phone) ? "To reach you about your account. Customers never see it." : "Include the country code, like +91 98765 43210"}
          bad={!phoneOk(draft.phone)}
        >
          <input type="tel" value={draft.phone} onChange={set("phone")} autoComplete="tel" aria-invalid={!phoneOk(draft.phone)} className={field} />
        </Field>
      </FormCard>
      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
    </Sheet>
  )
}
