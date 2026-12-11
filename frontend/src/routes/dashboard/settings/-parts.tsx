import { Dialog } from "radix-ui"

// Building blocks for the Settings page, drawn from the Settings design. Colours come from the
// shared --op-* tokens so the page follows light and dark like the rest of the dashboard.

export const ICON = {
  mail: "M4 6.5h16v11H4zM4.5 7l7.5 6 7.5-6",
  phone: "M8 3.5h8v17H8zM11 17.5h2",
  lock: "M7 10.5V8a5 5 0 0 1 10 0v2.5M5.5 10.5h13v9h-13zM12 14v2",
  devices: "M3.5 6h12v9h-12zM2 18h15M17.5 9h4v10h-4z",
  laptop: "M4.5 6h15v10h-15zM2.5 19h19",
  tablet: "M5.5 3.5h13v17h-13zM11 17.5h2",
  wa: "M12 3.5a8.5 8.5 0 0 1 7.4 12.7l1.1 4.3-4.4-1.1A8.5 8.5 0 1 1 12 3.5z",
  store: "M4.5 9.5 6 4.5h12l1.5 5M4.5 9.5h15M5.5 12v7.5h13V12M10 19.5v-4h4v4",
  globe: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM3.5 12h17M12 3.5c2.3 2.4 3.5 5.2 3.5 8.5s-1.2 6.1-3.5 8.5c-2.3-2.4-3.5-5.2-3.5-8.5s1.2-6.1 3.5-8.5z",
  pin: "M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11zM12 7.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z",
  clock: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 7.5V12l3 2",
  pencil: "M14.5 5.5l4 4L9 19H5v-4z",
  close: "m6 6 12 12M18 6 6 18",
  padlock: "M7 10.5V8a5 5 0 0 1 10 0v2.5M5.5 10.5h13v9h-13z",
}

export const ghostBtn =
  "inline-flex min-h-8 flex-none cursor-pointer items-center justify-center rounded-full border border-[var(--op-line-4)] bg-[var(--op-card)] px-3 text-[13px] font-semibold text-[var(--op-ink)] no-underline disabled:opacity-50"

export const field =
  "w-full min-w-0 rounded-xl border-0 bg-[var(--op-field)] px-3 py-[11px] text-sm max-sm:text-base text-[var(--op-ink)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] outline-none focus-visible:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]"

const TONE = {
  ok: "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]",
  warn: "bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]",
  neutral: "bg-[var(--op-chip)] text-[var(--op-ink-3)] shadow-[inset_0_0_0_1px_var(--op-line-4)]",
  brand: "bg-[var(--op-peach)] text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]",
}
export type Tone = keyof typeof TONE

export function Badge({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return <span className={`flex-none rounded-md px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${TONE[tone]}`}>{children}</span>
}

export function Panel({ label, className = "", children }: { label: string; className?: string; children: React.ReactNode }) {
  return (
    <section aria-label={label} className={`flex min-w-0 flex-col rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] px-[22px] pt-5 pb-2 ${className}`}>
      {children}
    </section>
  )
}

export function PanelHead({ title, sub, children }: { title: string; sub?: string; children?: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 pb-1.5">
      <div className="min-w-0">
        <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">{title}</h2>
        {sub && <div className="mt-0.5 text-xs text-[var(--op-muted)]">{sub}</div>}
      </div>
      {children}
    </div>
  )
}

export function Icon({ d, size = 16, width = 1.9 }: { d: string; size?: number; width?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" className="flex-none">
      <path d={d} />
    </svg>
  )
}

// One line of a card: icon tile, title, current value, optional badge or action word, chevron.
// Without onClick it is a plain detail line, for cards whose one Edit button covers every line.
export function SettingRow({ icon, neutral, stack, title, value, badge, action, onClick }: {
  icon: string
  neutral?: boolean
  // For a narrow card, where title and value never fit side by side.
  stack?: boolean
  title: string
  value: string
  badge?: React.ReactNode
  action?: string
  onClick?: () => void
}) {
  const Row = onClick ? "button" : "div"
  return (
    <Row
      {...(onClick && { type: "button" as const, onClick })}
      className={`flex min-h-[52px] w-full items-center gap-3 border-0 border-t border-[var(--op-line-2)] bg-transparent py-2 text-left font-[inherit] text-[var(--op-ink)] ${onClick ? "cursor-pointer" : ""}`}
    >
      <span className={`flex size-[30px] flex-none items-center justify-center rounded-[10px] ${neutral ? "bg-[var(--op-chip)] text-[var(--op-ink-2)]" : "bg-[var(--op-peach-2)] text-[#C2410C]"}`}>
        <Icon d={icon} />
      </span>
      {/* Title over value on a phone; side by side once there is room. */}
      <span className={`flex min-w-0 flex-1 flex-col gap-0.5 ${stack ? "" : "sm:flex-row sm:items-center sm:gap-3"}`}>
        <span className={`text-sm font-semibold ${stack ? "" : "sm:flex-[0_0_150px]"}`}>{title}</span>
        <span className={`min-w-0 truncate text-[13px] text-[var(--op-muted)] ${stack ? "" : "sm:flex-1"}`}>{value}</span>
      </span>
      {badge}
      {action && <span className="flex-none text-[13px] font-semibold text-[#C2410C]">{action}</span>}
      {onClick && <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#AEAEB2" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="flex-none"><path d="m9 6 6 6-6 6" /></svg>}
    </Row>
  )
}

export function FormCard({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`rounded-2xl bg-[var(--op-card)] px-4 py-3.5 shadow-[inset_0_0_0_1px_var(--op-line)] ${className}`}>{children}</div>
}

export function Field({ label, hint, bad, badge, span2, children }: {
  label: string
  hint?: string
  bad?: boolean
  badge?: React.ReactNode
  span2?: boolean
  children: React.ReactNode
}) {
  return (
    <label className={`flex min-w-0 flex-col gap-1.5 ${span2 ? "col-span-2" : "max-sm:col-span-2"}`}>
      <span className="flex items-center gap-2">
        <span className="text-xs font-semibold text-[var(--op-ink-2)]">{label}</span>
        {badge}
      </span>
      {children}
      {hint && <span className={`text-xs leading-snug ${bad ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>{hint}</span>}
    </label>
  )
}

export const sheetCancelBtn =
  "min-h-11 cursor-pointer rounded-full border-0 bg-[var(--op-field)] px-[18px] text-sm font-semibold text-[var(--op-ink)]"

export function SheetSave({ enabled, busy, children, onClick }: { enabled: boolean; busy?: boolean; children: React.ReactNode; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!enabled || busy}
      className={`min-h-11 rounded-full border-0 px-5 text-sm font-semibold ${enabled ? "cursor-pointer bg-[#C2410C] text-white" : "cursor-not-allowed bg-[var(--op-field)] text-[#AEAEB2]"}`}
    >
      {children}
    </button>
  )
}

// A confirm dialog is a native <dialog> on top of this one, so clicks and Escape inside it are not
// ours to treat as "outside" and must not close the sheet.
const inConfirm = (e: Event) => (e.target as HTMLElement | null)?.closest?.("dialog") != null

export function Sheet({ title, sub, onRequestClose, onEnter, footer, children }: {
  title: string
  sub: string
  onRequestClose: () => void
  // Enter in a text field saves, like a form would; the sheets have no <form> because Save lives in the footer.
  onEnter?: () => void
  footer: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <Dialog.Root open onOpenChange={(open) => !open && onRequestClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-[rgba(20,20,20,0.28)]" />
        <Dialog.Content
          onInteractOutside={(e) => inConfirm(e) && e.preventDefault()}
          onFocusOutside={(e) => inConfirm(e) && e.preventDefault()}
          onEscapeKeyDown={(e) => document.querySelector("dialog[open]") && e.preventDefault()}
          className="op-app fixed inset-y-3 right-3 z-50 flex w-[480px] max-w-[calc(100vw-24px)] flex-col overflow-hidden rounded-[22px] bg-[var(--op-panel)] text-sm text-[var(--op-ink)] shadow-[0_24px_60px_rgba(20,20,20,0.25)] outline-none"
        >
          <div className="flex items-center gap-3 px-5 pt-[18px] pb-1">
            <Dialog.Title className="op-display m-0 flex-1 text-[22px] font-semibold tracking-[-0.02em]">{title}</Dialog.Title>
            <button type="button" onClick={onRequestClose} aria-label="Close" className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--op-field)] text-[var(--op-ink-2)]">
              <Icon d={ICON.close} size={14} width={2.2} />
            </button>
          </div>
          <Dialog.Description className="m-0 px-5 pb-2.5 text-[13px] leading-[1.45] text-[var(--op-muted)]">{sub}</Dialog.Description>
          <div
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing && onEnter && (e.target as HTMLElement).tagName === "INPUT") {
                e.preventDefault()
                onEnter()
              }
            }}
            className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-5 pt-1.5 pb-4"
          >
            {children}
          </div>
          <div className="flex flex-none justify-end gap-2.5 border-t border-[var(--op-line)] bg-[var(--op-card)] px-5 py-3.5">{footer}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
