import { Link } from "@tanstack/react-router"

import { Logo } from "@/components/dashboard-shell"
import { ThemeToggle } from "@/components/theme-toggle"

// Public site chrome (home, features, developers, roadmap) in the dashboard's warm style.

const NAV = [
  { to: "/features", label: "Features" },
  { to: "/developers", label: "Developers" },
  { to: "/roadmap", label: "Roadmap" },
] as const

export const sitePrimary =
  "inline-flex min-h-12 items-center justify-center gap-2 rounded-full bg-[#C2410C] px-6 text-[15px] font-semibold text-white no-underline shadow-[0_1px_2px_rgba(124,45,18,0.2)] hover:bg-[var(--op-rust)]"
export const siteOutline =
  "inline-flex min-h-12 items-center justify-center gap-2 rounded-full border-[1.5px] border-[var(--op-rust)] px-6 text-[15px] font-semibold text-[var(--op-rust)] no-underline hover:bg-[var(--op-peach-2)]"

function SiteHeader() {
  const link = "rounded-full px-3.5 py-2 text-[15px] font-medium text-[var(--op-ink-2)] no-underline hover:bg-[var(--op-card)] hover:text-[var(--op-ink)]"
  return (
    <header className="sticky top-3 z-40 mx-auto flex w-full max-w-6xl items-center justify-between gap-2 rounded-[20px] bg-[var(--op-panel)]/90 py-2 pr-2 pl-3 sm:gap-3 sm:pl-4 shadow-[0_1px_2px_rgba(20,20,20,0.04),0_0_0_1px_rgba(20,20,20,0.04)] backdrop-blur">
      <Link to="/" className="flex items-center gap-2.5 text-[var(--op-ink)] no-underline">
        <Logo size={30} />
        <span className="op-display text-lg font-bold tracking-[-0.035em]">OpenPing</span>
      </Link>
      <nav aria-label="Site" className="hidden items-center gap-1 md:flex">
        {NAV.map((n) => (
          <Link key={n.to} to={n.to} className={link} activeProps={{ className: "bg-[var(--op-card)] text-[var(--op-ink)]" }}>
            {n.label}
          </Link>
        ))}
      </nav>
      <div className="flex items-center gap-2">
        <ThemeToggle />
        <Link to="/login" className="hidden rounded-full px-4 py-2 text-[15px] font-semibold text-[var(--op-ink)] no-underline hover:bg-[var(--op-card)] sm:block">
          Sign in
        </Link>
        <Link to="/developers" className="inline-flex min-h-10 items-center rounded-full bg-[#C2410C] px-3 text-[13px] font-semibold whitespace-nowrap text-white no-underline min-[360px]:px-4 min-[360px]:text-sm">
          Self-host it
        </Link>
        {/* Native disclosure for the phone menu; no JS state needed. */}
        <details className="relative md:hidden">
          <summary aria-label="Menu" className="flex size-10 cursor-pointer list-none items-center justify-center rounded-full bg-[var(--op-card)] [&::-webkit-details-marker]:hidden">
            <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="1.8" strokeLinecap="round"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
          </summary>
          <div className="absolute right-0 mt-2 flex w-48 flex-col rounded-2xl bg-[var(--op-card)] p-2 shadow-[0_18px_40px_rgba(20,20,20,0.14)]">
            {NAV.map((n) => (
              <Link key={n.to} to={n.to} className="rounded-xl px-3 py-2.5 text-[15px] text-[var(--op-ink)] no-underline hover:bg-[var(--op-panel)]">
                {n.label}
              </Link>
            ))}
            <Link to="/login" className="rounded-xl px-3 py-2.5 text-[15px] font-semibold text-[var(--op-ink)] no-underline hover:bg-[var(--op-panel)]">
              Sign in
            </Link>
          </div>
        </details>
      </div>
    </header>
  )
}

function SiteFooter() {
  return (
    <footer className="mx-auto mt-3 flex w-full max-w-6xl flex-col gap-6 rounded-3xl bg-[var(--op-panel)] px-6 py-8 sm:flex-row sm:items-start sm:justify-between sm:px-10">
      <div className="flex max-w-xs flex-col gap-2">
        <Link to="/" className="flex items-center gap-2.5 text-[var(--op-ink)] no-underline">
          <Logo size={26} />
          <span className="op-display text-base font-bold tracking-[-0.035em]">OpenPing</span>
        </Link>
        <p className="m-0 text-[13px] leading-relaxed text-[var(--op-muted)]">
          A self-hosted WhatsApp workspace on the official Cloud API. Apache 2.0 licensed.
        </p>
      </div>
      <div className="flex gap-12 text-sm">
        <div className="flex flex-col gap-2">
          <span className="text-xs font-semibold text-[var(--op-muted)]">Product</span>
          <Link to="/features" className="text-[var(--op-ink)] no-underline hover:underline">Features</Link>
          <Link to="/roadmap" className="text-[var(--op-ink)] no-underline hover:underline">Roadmap</Link>
        </div>
        <div className="flex flex-col gap-2">
          <span className="text-xs font-semibold text-[var(--op-muted)]">Run it</span>
          <Link to="/developers" className="text-[var(--op-ink)] no-underline hover:underline">Self-hosting</Link>
          <Link to="/login" className="text-[var(--op-ink)] no-underline hover:underline">Sign in</Link>
        </div>
      </div>
    </footer>
  )
}

export function SiteLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="op-app min-h-dvh bg-[var(--op-bg)] px-3 pt-3 pb-3 text-[var(--op-ink)]">
      <SiteHeader />
      <main className="mx-auto mt-3 flex w-full max-w-6xl flex-col gap-3">{children}</main>
      <SiteFooter />
    </div>
  )
}

// A rounded panel section; `tone` picks the light panel, white card, or the dark ember card.
export function Panel({ tone = "light", className = "", children, ...rest }: { tone?: "light" | "white" | "dark" } & React.ComponentProps<"section">) {
  const bg = tone === "dark" ? "op-ember" : tone === "white" ? "border border-[var(--op-line)] bg-[var(--op-card)]" : "bg-[var(--op-panel)]"
  return (
    <section className={`rounded-3xl px-6 py-12 sm:px-10 sm:py-16 ${bg} ${className}`} {...rest}>
      {children}
    </section>
  )
}

export function Eyebrow({ children }: { children: React.ReactNode }) {
  return <p className="m-0 mb-3 text-[13px] font-semibold text-[#C2410C]">{children}</p>
}

export function SoonChip() {
  return <span className="rounded-md bg-[var(--op-peach)] px-1.5 py-0.5 text-[11px] font-semibold whitespace-nowrap text-[var(--op-rust)]">Coming soon</span>
}
