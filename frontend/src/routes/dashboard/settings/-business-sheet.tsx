import { useRouter } from "@tanstack/react-router"
import { useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { Dropdown } from "@/components/ui/dropdown"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import type { MeUser } from "@/lib/auth"
import { COUNTRIES } from "@/lib/countries"

import { Field, FormCard, Sheet, SheetSave, field, sheetCancelBtn } from "./-parts"

const WEBSITE = /^(https?:\/\/)?[^\s/$.?#]+\.[^\s]{2,}$/i

export const addressText = (a: MeUser["address"]) => [a?.address_line_1, a?.city, a?.state, a?.postal_code].map((part) => part?.trim()).filter(Boolean).join(", ")

const offsets = new Map<string, string>()

// "Asia/Kolkata (GMT+5:30)": the place, then how far it is from London.
export function zoneLabel(zone: string) {
  if (!offsets.has(zone)) {
    let offset = ""
    try {
      const name = new Intl.DateTimeFormat("en", { timeZone: zone, timeZoneName: "longOffset" }).formatToParts(new Date()).find((p) => p.type === "timeZoneName")?.value ?? ""
      offset = name.replace(/([+-])0?(\d+)/, "$1$2")
    } catch {
      /* an unknown zone just shows its name */
    }
    offsets.set(zone, offset)
  }
  const offset = offsets.get(zone)
  return `${zone.replace(/_/g, " ")}${offset ? ` (${offset})` : ""}`
}

// Browsers still list a few places under their old names.
const RENAMED: Record<string, string> = {
  "Asia/Calcutta": "Asia/Kolkata",
  "Asia/Saigon": "Asia/Ho_Chi_Minh",
  "Asia/Katmandu": "Asia/Kathmandu",
  "Asia/Rangoon": "Asia/Yangon",
  "Europe/Kiev": "Europe/Kyiv",
}

function zoneList(current: string) {
  const supported = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf?.("timeZone") ?? []
  return [...new Set([...supported.map((zone) => RENAMED[zone] ?? zone), current].filter(Boolean))].sort()
}

export function BusinessSheet({ user, onClose }: { user: MeUser; onClose: () => void }) {
  const router = useRouter()
  const start = {
    org: user.org_name ?? "",
    website: user.org_website ?? "",
    street: user.address?.address_line_1 ?? "",
    city: user.address?.city ?? "",
    state: user.address?.state ?? "",
    pin: user.address?.postal_code ?? "",
    country: user.address?.country ?? "",
    zone: user.timezone ?? "",
  }
  // No zone saved yet: offer the browser's, so the first save is one click. Browsers may report
  // an old name, so it goes through RENAMED like the list does.
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone ?? ""
  const detected = !start.zone ? (RENAMED[browserZone] ?? browserZone) : ""
  // The suggestion is not an edit: closing without touching anything must not ask about discarding it.
  const base = { ...start, zone: start.zone || detected }
  const [draft, setDraft] = useState(base)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const set = (key: keyof typeof start) => (e: React.ChangeEvent<HTMLInputElement>) => setDraft((d) => ({ ...d, [key]: e.target.value.slice(0, key === "website" ? 200 : 120) }))

  const dirty = (Object.keys(base) as (keyof typeof base)[]).some((k) => draft[k].trim() !== base[k])
  const saveable = dirty || !!detected
  const nameOk = draft.org.trim().length > 1
  const websiteOk = draft.website.trim() === "" || WEBSITE.test(draft.website.trim())
  const valid = nameOk && websiteOk

  async function close() {
    if (!dirty || (await confirmAction("Discard your changes?", "You made changes but didn’t save them.", "Discard", { cancel: "Keep editing" }))) onClose()
  }

  async function save() {
    if (!saveable || !valid || saving) return
    setError("")
    setSaving(true)
    try {
      const res = await fetch(`${API}/auth/business`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          org_name: draft.org,
          org_website: draft.website,
          address_line_1: draft.street,
          city: draft.city,
          state: draft.state,
          postal_code: draft.pin,
          country: draft.country,
          timezone: draft.zone,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save your business details"))
        return
      }
      toast.success("Business details saved.")
      await router.invalidate()
      onClose()
    } catch {
      setError("Could not reach the server")
    } finally {
      setSaving(false)
    }
  }

  return (
    <Sheet
      title="Edit business details"
      sub="Your organization, as Meta and your customers know it."
      onRequestClose={close}
      onEnter={save}
      footer={
        <>
          <button type="button" onClick={close} className={sheetCancelBtn}>Cancel</button>
          <SheetSave enabled={saveable && valid} busy={saving} onClick={save}>{saving ? "Saving…" : "Save changes"}</SheetSave>
        </>
      }
    >
      <FormCard className="grid grid-cols-2 gap-3">
        <Field label="Business name" span2 hint={nameOk ? "Use the same legal name as on Meta." : "Enter your business name"} bad={!nameOk}>
          <input value={draft.org} onChange={set("org")} autoComplete="organization" aria-invalid={!nameOk} className={field} />
        </Field>
        <Field label="Website" span2 hint={websiteOk ? undefined : "Enter a website like yourbusiness.com"} bad={!websiteOk}>
          <input value={draft.website} onChange={set("website")} placeholder="yourbusiness.com" autoComplete="url" inputMode="url" aria-invalid={!websiteOk} className={field} />
        </Field>
        <Field label="Address" span2>
          <input value={draft.street} onChange={set("street")} autoComplete="address-line1" className={field} />
        </Field>
        <Field label="City">
          <input value={draft.city} onChange={set("city")} autoComplete="address-level2" className={field} />
        </Field>
        <Field label="State">
          <input value={draft.state} onChange={set("state")} autoComplete="address-level1" className={field} />
        </Field>
        <Field label="ZIP / postal code">
          <input value={draft.pin} onChange={set("pin")} autoComplete="postal-code" className={field} />
        </Field>
        <Field label="Country">
          <input value={draft.country} onChange={set("country")} autoComplete="country-name" list="business-countries" className={field} />
          <datalist id="business-countries">
            {COUNTRIES.map((c) => <option key={c.iso} value={c.name} />)}
          </datalist>
        </Field>
        <Field label="Time zone" span2 hint={detected && draft.zone === detected ? "Detected from your browser. Save to keep it." : "Used for scheduled campaigns and reports."}>
          <Dropdown
            look="filled"
            size="lg"
            aria-label="Time zone"
            value={draft.zone}
            onChange={(zone) => setDraft((d) => ({ ...d, zone }))}
            placeholder="Choose a time zone"
            options={zoneList(base.zone).map((zone) => ({ value: zone, label: zoneLabel(zone) }))}
            className="min-h-11 text-sm"
          />
        </Field>
      </FormCard>
      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
    </Sheet>
  )
}
