import { useState } from "react"
import { toast } from "sonner"

import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { Badge, ghostBtn, ICON, Icon, Sheet, SheetSave, sheetCancelBtn } from "./-parts"

export type Device = {
  id: string
  device: string
  kind: "computer" | "phone" | "tablet"
  last_seen_at: string
  current: boolean
}

const KIND_ICON = { computer: ICON.laptop, phone: ICON.phone, tablet: ICON.tablet }

const clock = (d: Date) => d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })

function lastActive(iso: string) {
  const then = new Date(iso)
  const now = new Date()
  if (now.getTime() - then.getTime() < 5 * 60_000) return "active now"
  const days = Math.round((new Date(now.toDateString()).getTime() - new Date(then.toDateString()).getTime()) / 86_400_000)
  if (days <= 0) return `today, ${clock(then)}`
  if (days === 1) return `yesterday, ${clock(then)}`
  return then.toLocaleDateString("en-GB", { day: "numeric", month: "short" })
}

export const devicesText = (n: number) => `${n} ${n === 1 ? "device" : "devices"}`

export function DevicesSheet({ devices, onChanged, onClose }: { devices: Device[]; onChanged: () => Promise<void>; onClose: () => void }) {
  const [busy, setBusy] = useState<string | null>(null)
  const others = devices.filter((d) => !d.current)

  async function signOut(path: string, done: string) {
    setBusy(path)
    try {
      const res = await fetch(`${API}/auth/sessions${path}`, { method: "DELETE", credentials: "include" })
      // 404: it was already signed out somewhere else, which is what was asked for.
      if (!res.ok && res.status !== 404) {
        const data = await res.json().catch(() => ({}))
        toast.error(formatError(data.detail, "Could not log out that device"))
        return
      }
      toast.success(done)
      await onChanged()
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(null)
    }
  }

  return (
    <Sheet
      title="Where you’re signed in"
      sub={`${devicesText(devices.length)} right now.`}
      onRequestClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose} className={sheetCancelBtn}>Done</button>
          {others.length > 0 && (
            <SheetSave enabled busy={busy !== null} onClick={() => signOut("", `Logged out of ${others.length === 1 ? "1 other device" : `${others.length} other devices`}.`)}>
              Log out everywhere else
            </SheetSave>
          )}
        </>
      }
    >
      <ul className="m-0 flex list-none flex-col rounded-2xl bg-[var(--op-card)] px-4 py-1 shadow-[inset_0_0_0_1px_var(--op-line)]">
        {devices.map((d) => (
          <li key={d.id} className="flex items-center gap-3 border-b border-[var(--op-line-2)] py-2.5 last:border-b-0">
            <span className={`flex size-9 flex-none items-center justify-center rounded-xl ${d.current ? "bg-[var(--op-peach-2)] text-[#C2410C]" : "bg-[var(--op-chip)] text-[var(--op-ink-2)]"}`}>
              <Icon d={KIND_ICON[d.kind] ?? ICON.laptop} size={17} width={1.8} />
            </span>
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <span className="text-sm font-semibold">{d.device}</span>
              <span className="text-xs text-[var(--op-muted)]">{d.current ? "active now" : lastActive(d.last_seen_at)}</span>
            </span>
            {d.current ? (
              <Badge tone="ok">This device</Badge>
            ) : (
              <button type="button" disabled={busy !== null} onClick={() => signOut(`/${d.id}`, `Logged out ${d.device}.`)} className={ghostBtn}>Log out</button>
            )}
          </li>
        ))}
      </ul>
      <p className="m-0 text-xs leading-[1.45] text-[var(--op-muted)]">Don’t recognise a device? Log it out, then change your password.</p>
    </Sheet>
  )
}
