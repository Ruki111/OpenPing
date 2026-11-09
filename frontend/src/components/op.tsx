import { useState } from "react"

// Small building blocks shared by the dashboard pages (design: warm light, rounded cards).

export const card = "rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)]"
export const primaryBtn =
  "flex min-h-[46px] cursor-pointer items-center gap-2.5 rounded-full border-0 bg-[#C2410C] pr-[22px] pl-2 text-[15px] font-semibold text-white no-underline shadow-[0_1px_2px_rgba(124,45,18,0.2)] disabled:opacity-60"
export const outlineBtn =
  "flex min-h-[46px] cursor-pointer items-center rounded-full border-[1.5px] border-[var(--op-rust)] bg-transparent px-[22px] text-[15px] font-semibold text-[var(--op-rust)] no-underline"

function PageButton({ dir, disabled, onClick }: { dir: "prev" | "next"; disabled: boolean; onClick: () => void }) {
  const next = dir === "next"
  return (
    <button
      type="button"
      aria-label={next ? "Next page" : "Previous page"}
      disabled={disabled}
      onClick={onClick}
      className={`flex size-9 cursor-pointer items-center justify-center rounded-full disabled:cursor-default disabled:opacity-40 ${next ? "border-0 bg-[var(--op-solid)]" : "border border-[var(--op-line-4)] bg-[var(--op-card)]"}`}
    >
      <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke={next ? "#FFFFFF" : "var(--op-ink)"} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <path d={next ? "m9 6 6 6-6 6" : "m15 6-6 6 6 6"} />
      </svg>
    </button>
  )
}

/** "Showing 51–100 of 6,000" with previous and next. `page` counts from 0. */
export function Pager({ page, size, count, total, busy = false, onPage }: { page: number; size: number; count: number; total: number; busy?: boolean; onPage: (page: number) => void }) {
  const start = page * size
  return (
    <div className="flex flex-wrap items-center justify-between gap-2.5 px-[18px] py-3 text-[13px] text-[var(--op-muted)]">
      <span>Showing {count ? start + 1 : 0}–{start + count} of {total.toLocaleString()}</span>
      <div className="flex gap-1.5">
        <PageButton dir="prev" disabled={page === 0 || busy} onClick={() => onPage(page - 1)} />
        <PageButton dir="next" disabled={start + size >= total || busy} onClick={() => onPage(page + 1)} />
      </div>
    </div>
  )
}

/** Page state tied to `key` (the filters): new filters start on the first page. */
export function usePage(key: string): [number, (page: number) => void] {
  const [state, setState] = useState({ key, page: 0 })
  return [state.key === key ? state.page : 0, (page) => setState({ key, page })]
}

export function Soon({ children = "Coming soon" }: { children?: React.ReactNode }) {
  return <span className="rounded-md bg-[var(--op-peach)] px-1.5 py-0.5 text-[11px] font-semibold whitespace-nowrap text-[var(--op-rust)]">{children}</span>
}

export function PlusDisc() {
  return (
    <span className="flex size-8 items-center justify-center rounded-full bg-white/18">
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-card)" strokeWidth="2.2" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg>
    </span>
  )
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle: React.ReactNode; children?: React.ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="op-display m-0 text-[34px] leading-tight font-bold tracking-[0.011em]">{title}</h1>
        <div className="mt-1.5 text-[15px] text-[var(--op-muted)]">{subtitle}</div>
      </div>
      {children && <div className="flex flex-wrap gap-2.5">{children}</div>}
    </header>
  )
}

export function Arrow({ light }: { light?: boolean }) {
  return (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={light ? "var(--op-rust-2)" : "var(--op-ink)"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M7 17 17 7M8 7h9v9" />
    </svg>
  )
}

// Illustrated avatar from the design, picked deterministically from the name (same person, same face).
const BG = ["#FDE2E4", "#DDF0E6", "#E6E1FA", "#FFF1CC", "#DCEBFA", "#FFE6D5"]
const SKIN = [["#F6D2B8", "#E8B795"], ["#E3A77F", "#CF8E66"], ["#C68459", "#AE6E45"], ["#8D5A3B", "#784A2F"]]
const HAIR_COLOR = ["#1B1B1B", "#2A1A12", "#5A3520", "#C2410C"]
const SHIRT = ["#C2410C", "#F48B4A", "#7C2D12", "#141414", "#E2560F"]
const HAIR = [
  { front: "M11.6 17.5c-.6-6 3-9.8 8.4-9.8s9 3.8 8.4 9.8c-1.2-2.6-3.6-4.3-6.6-4.6-1.2 1.4-3.4 2.2-5.6 2.2-1.9 0-3.4.8-4.6 2.4z", back: "" },
  { front: "M11.6 17.5c0-5.6 3.6-8.9 8.4-8.9s8.4 3.3 8.4 8.9c-3-.5-6-2.2-7.8-4.6-1.6 2.6-5 4.3-9 4.6z", back: "M10.5 19c0-7.5 4-11.5 9.5-11.5S29.5 11.5 29.5 19v12h-19z" },
  { front: "M11.6 17c0-5.4 3.6-8.4 8.4-8.4s8.4 3 8.4 8.4c-2.4-2.2-5.2-3.4-8.4-3.4s-6 1.2-8.4 3.4z", back: "M20 3a4 4 0 1 1 0 8 4 4 0 0 1 0-8z" },
  { front: "M11 17.5c-1.8-3.2-.2-7 2.8-7.4.6-2.4 3.2-3.7 5.6-2.8 2-1.6 5.2-.8 6 1.6 2.8.6 3.8 4.2 2.6 7.4-.8-1.4-2-2.4-3.4-2.6-.8 1-2.6 1.4-4 .8-1.4 1.2-3.6 1.2-5 .2-1.6.6-3 1.4-4.6 2.8z", back: "" },
  { front: "M11.8 15.5c.8-4.2 4-6.6 8.2-6.6s7.4 2.4 8.2 6.6c-2.4-1.2-5.2-1.8-8.2-1.8s-5.8.6-8.2 1.8z", back: "" },
]
const BEARD = "M12.4 21c.4 4.8 3.4 7.6 7.6 7.6s7.2-2.8 7.6-7.6c-1 1.6-2.6 2.4-4.2 2.4-1 .9-2.2 1.3-3.4 1.3s-2.4-.4-3.4-1.3c-1.6 0-3.2-.8-4.2-2.4z"
const GLASSES = "M14.4 19.3a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0zM20.6 19.3a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0zM19.4 19.1h1.2"

export function Avatar({ name, size = 38 }: { name: string; size?: number }) {
  // FNV-1a: tiny, stable, spreads similar names apart.
  let h = 2166136261
  for (const c of name) h = Math.imul(h ^ c.charCodeAt(0), 16777619) >>> 0
  const pick = <T,>(list: T[], shift: number) => list[(h >>> shift) % list.length]
  const [skin, skin2] = pick(SKIN, 3)
  const hair = pick(HAIR, 6)
  const hc = pick(HAIR_COLOR, 9)
  return (
    <span aria-hidden="true" className="block flex-none overflow-hidden rounded-full" style={{ width: size, height: size }}>
      <svg viewBox="0 0 40 40" className="block size-full">
        <rect width="40" height="40" fill={pick(BG, 0)} />
        {hair.back && <path d={hair.back} fill={hc} />}
        <path d="M6 41c1-8 6.5-12.5 14-12.5S33 33 34 41z" fill={pick(SHIRT, 12)} />
        <path d="M17 23h6v7h-6z" fill={skin2} />
        <circle cx="11.8" cy="19.5" r="2" fill={skin} />
        <circle cx="28.2" cy="19.5" r="2" fill={skin} />
        <ellipse cx="20" cy="18.5" rx="8.2" ry="9.2" fill={skin} />
        <path d={hair.front} fill={hc} />
        {(h >>> 15) % 4 === 0 && <path d={BEARD} fill={hc} />}
        <circle cx="16.9" cy="19.3" r="1.15" fill="#2A1A10" />
        <circle cx="23.1" cy="19.3" r="1.15" fill="#2A1A10" />
        <circle cx="15" cy="22" r="1.5" fill="#FF6A4A" fillOpacity="0.25" />
        <circle cx="25" cy="22" r="1.5" fill="#FF6A4A" fillOpacity="0.25" />
        <path d="M17.6 23.3c1.4 1.3 3.4 1.3 4.8 0" fill="none" stroke="#2A1A10" strokeWidth="1" strokeLinecap="round" />
        {(h >>> 18) % 4 === 0 && <path d={GLASSES} fill="none" stroke="#2A1A10" strokeWidth="0.9" />}
      </svg>
    </span>
  )
}

export const STATUS = {
  Subscribed: "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]",
  "Opted out": "bg-[var(--op-bad-bg)] text-[var(--op-bad)] shadow-[inset_0_0_0_1px_var(--op-bad-line)]",
  "No marketing": "bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]",
  Brand: "bg-[var(--op-peach-2)] text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]",
} as const

export function Chip({ tone, children }: { tone: keyof typeof STATUS; children: React.ReactNode }) {
  return <span className={`rounded-md px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${STATUS[tone]}`}>{children}</span>
}

// Title row for pages one level down (new/edit/detail forms): back button, title, subtitle.
export function BackHeader({ back, title, badge, subtitle }: { back: React.ReactNode; title: string; badge?: React.ReactNode; subtitle?: React.ReactNode }) {
  return (
    <header className="flex items-start gap-3">
      {back}
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="op-display m-0 text-[30px] leading-tight font-bold tracking-[0.011em]">{title}</h1>
          {badge}
        </div>
        {subtitle && <p className="m-0 mt-1.5 text-[15px] text-[var(--op-muted)]">{subtitle}</p>}
      </div>
    </header>
  )
}

export const backBtn = "mt-1.5 flex size-10 flex-none items-center justify-center rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)]"

export function BackIcon() {
  return (
    <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="m15 6-6 6 6 6" /></svg>
  )
}

const dialogBtn = "inline-flex min-h-9 cursor-pointer items-center justify-center rounded-full px-4 text-[13px] font-semibold"

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className: string, text = "") {
  const node = document.createElement(tag)
  node.className = className
  node.textContent = text // text, never HTML: titles carry contact and template names
  return node
}

// In-app stand-in for window.confirm. Resolves true only when the action button is pressed;
// Escape, a backdrop click or the cancel button resolve false.
export function confirmAction(title: string, body: string, action: string, options: { cancel?: string; danger?: boolean } = {}): Promise<boolean> {
  // pointer-events-auto: a Radix sheet underneath turns them off for the whole page.
  const dialog = el("dialog", `op-app ${card} pointer-events-auto m-auto w-[min(420px,calc(100vw-32px))] p-0 text-[var(--op-ink)] shadow-[0_24px_60px_rgba(0,0,0,0.35)] backdrop:bg-black/50`)
  // Padding sits on the form so a click on the dialog element itself can only be the backdrop.
  const form = el("form", "m-0 flex flex-col gap-2 p-6")
  form.method = "dialog"
  const buttons = el("div", "mt-4 flex justify-end gap-2")
  const back = el("button", `${dialogBtn} border border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)]`, options.cancel ?? "Go back")
  back.value = "back"
  back.autofocus = true // a stray Enter must not confirm a destructive action
  const confirm = el("button", `${dialogBtn} border-0 ${options.danger ? "bg-[#A12A2A]" : "bg-[#C2410C]"} text-white`, action)
  confirm.value = "ok"
  buttons.append(back, confirm)
  const heading = el("h2", "op-display m-0 text-lg font-semibold", title)
  const text = el("p", "m-0 text-sm leading-relaxed text-[var(--op-muted)]", body)
  // Fixed ids are safe: the dialog is modal, so only one exists at a time.
  heading.id = "confirm-title"
  text.id = "confirm-body"
  dialog.setAttribute("aria-labelledby", heading.id)
  dialog.setAttribute("aria-describedby", text.id)
  form.append(heading, text, buttons)
  dialog.append(form)
  dialog.addEventListener("click", (e) => e.target === dialog && dialog.close())
  document.body.append(dialog)
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      resolve(dialog.returnValue === "ok")
      dialog.remove()
    })
    dialog.showModal()
  })
}

// Loading placeholders that hold the shape of what is coming, instead of "Loading…" text.
export function Skeleton({ className = "", size }: { className?: string; size?: number }) {
  return <span aria-hidden="true" className={`block animate-pulse rounded-lg bg-[var(--op-chip)] ${className}`} style={size ? { width: size, height: size } : undefined} />
}

/** `n` list rows of avatar, title and subtitle, the shape most dashboard lists take. */
export function SkeletonRows({ n = 3, avatar = 38 }: { n?: number; avatar?: number }) {
  return (
    <div role="status" aria-label="Loading" className="flex w-full flex-col">
      {Array.from({ length: n }, (_, i) => (
        <div key={i} className="flex items-center gap-3 py-2.5">
          <Skeleton className="flex-none rounded-full" size={avatar} />
          <span className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Skeleton className="h-3.5 w-[45%]" />
            <Skeleton className="h-3 w-[70%]" />
          </span>
        </div>
      ))}
    </div>
  )
}
