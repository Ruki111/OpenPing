import { Link } from "@tanstack/react-router"

import { Logo } from "@/components/dashboard-shell"
import { ThemeToggle } from "@/components/theme-toggle"

// Shared frame for sign-in, sign-up, email verification and onboarding.
export function AuthLayout({
  title,
  subtitle,
  eyebrow,
  wide,
  children,
}: {
  title: string
  subtitle?: React.ReactNode
  eyebrow?: string
  wide?: boolean
  children: React.ReactNode
}) {
  return (
    <div className="op-app flex min-h-dvh gap-3 bg-[var(--op-bg)] p-3 text-sm text-[var(--op-ink)]">
      <main className="flex flex-1 flex-col rounded-3xl bg-[var(--op-panel)] px-6 py-6 sm:px-10">
<div className="flex items-center justify-between gap-3">
        <Link to="/" className="flex items-center gap-2.5 self-start text-[var(--op-ink)] no-underline">
          <Logo size={30} />
          <span className="op-display text-lg font-bold tracking-[-0.035em]">OpenPing</span>
        </Link>
          <ThemeToggle />
        </div>
        <div className={`m-auto w-full py-10 ${wide ? "max-w-xl" : "max-w-sm"}`}>
          {eyebrow && <p className="m-0 mb-2 text-xs font-semibold text-[var(--op-rust)]">{eyebrow}</p>}
          <h1 className="op-display m-0 text-[34px] leading-tight font-bold tracking-[0.011em]">{title}</h1>
          {subtitle && <div className="mt-1.5 mb-7 text-[15px] text-[var(--op-muted)]">{subtitle}</div>}
          {!subtitle && <div className="mb-7" />}
          {children}
        </div>
      </main>
      <aside className="op-ember hidden w-[42%] max-w-[560px] flex-col justify-end gap-4 rounded-3xl p-10 lg:flex">
        <h2 className="op-display m-0 text-[40px] leading-[1.1] font-semibold tracking-[-0.03em]">
          Every WhatsApp conversation, <span className="text-[#FFB27A]">in one place.</span>
        </h2>
        <ul className="m-0 flex list-none flex-col gap-2.5 p-0 text-[15px] text-[#D6CCC6]">
          {["Campaigns to your contact lists", "A shared inbox for your team", "Templates synced with Meta"].map((t) => (
            <li key={t} className="flex items-center gap-2.5">
              <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFB27A" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M20 6 9 17l-5-5" /></svg>
              {t}
            </li>
          ))}
        </ul>
      </aside>
    </div>
  )
}

// Form styles shared by the auth pages.
export const authInput =
  "h-11 w-full rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3.5 text-sm text-[var(--op-ink)] outline-none focus:border-[#E8A57E] focus:shadow-[0_0_0_4px_rgba(226,86,15,0.12)]"
export const authLabel = "flex flex-col gap-1.5 text-[13px] font-medium text-[var(--op-ink-2)]"
export const authPrimary =
  "flex min-h-12 w-full cursor-pointer items-center justify-center rounded-full border-0 bg-[#C2410C] px-6 text-[15px] font-semibold text-white disabled:cursor-default disabled:opacity-60"
export const authSecondary =
  "flex min-h-12 w-full cursor-pointer items-center justify-center rounded-full border-[1.5px] border-[var(--op-rust)] bg-transparent px-6 text-[15px] font-semibold text-[var(--op-rust)] disabled:cursor-default disabled:opacity-60"
export const authLink = "font-semibold text-[#C2410C] no-underline hover:underline"
