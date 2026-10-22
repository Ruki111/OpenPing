// Small building blocks shared by the dashboard pages (design: warm light, rounded cards).

export const card = "rounded-[22px] border border-[#EEEEEA] bg-white"
export const primaryBtn =
  "flex min-h-[46px] cursor-pointer items-center gap-2.5 rounded-full border-0 bg-[#C2410C] pr-[22px] pl-2 text-[15px] font-semibold text-white no-underline shadow-[0_1px_2px_rgba(124,45,18,0.2)] disabled:opacity-60"
export const outlineBtn =
  "flex min-h-[46px] cursor-pointer items-center rounded-full border-[1.5px] border-[#9A3412] bg-transparent px-[22px] text-[15px] font-semibold text-[#9A3412] no-underline"

export function Soon({ children = "Coming soon" }: { children?: React.ReactNode }) {
  return <span className="rounded-md bg-[#FFE6D5] px-1.5 py-0.5 text-[11px] font-semibold whitespace-nowrap text-[#9A3412]">{children}</span>
}

export function PlusDisc() {
  return (
    <span className="flex size-8 items-center justify-center rounded-full bg-white/18">
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="2.2" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg>
    </span>
  )
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle: string; children?: React.ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="op-display m-0 text-[34px] leading-tight font-bold tracking-[0.011em]">{title}</h1>
        <div className="mt-1.5 text-[15px] text-[#6E6E73]">{subtitle}</div>
      </div>
      {children && <div className="flex flex-wrap gap-2.5">{children}</div>}
    </header>
  )
}

export function Arrow({ light }: { light?: boolean }) {
  return (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={light ? "#7C2D12" : "#141414"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M7 17 17 7M8 7h9v9" />
    </svg>
  )
}

// Initials on a tint picked from the name, so the same person keeps the same colour.
const TINTS = ["#FDE2E4", "#DDF0E6", "#E6E1FA", "#FFF1CC", "#DCEBFA", "#FFE6D5"]
export function Initials({ name, size = 38 }: { name: string; size?: number }) {
  const text = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") || "?"
  const tint = TINTS[[...name].reduce((n, c) => n + c.charCodeAt(0), 0) % TINTS.length]
  return (
    <span aria-hidden="true" className="flex flex-none items-center justify-center rounded-full font-semibold text-[#3A3A3C]" style={{ width: size, height: size, background: tint, fontSize: size * 0.36 }}>
      {text}
    </span>
  )
}

export const STATUS = {
  Subscribed: "bg-[#EEF8F1] text-[#16692E] shadow-[inset_0_0_0_1px_#C7E6D1]",
  "Opted out": "bg-[#FDF0F0] text-[#A12A2A] shadow-[inset_0_0_0_1px_#F2CFCF]",
  "No marketing": "bg-[#FFF8E6] text-[#8A5A00] shadow-[inset_0_0_0_1px_#F3DFAE]",
  Brand: "bg-[#FFF5EE] text-[#9A3412] shadow-[inset_0_0_0_1px_#F1CDB3]",
} as const

export function Chip({ tone, children }: { tone: keyof typeof STATUS; children: React.ReactNode }) {
  return <span className={`rounded-md px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${STATUS[tone]}`}>{children}</span>
}
