import { createFileRoute, Link } from "@tanstack/react-router"

import { seo } from "@/lib/seo"
import { SiteLayout, SoonChip, sitePrimary } from "@/components/site"
import { Glyph, ICON, type IconName } from "@/components/site-cards"

export const Route = createFileRoute("/roadmap")({
  ssr: true,
  head: () =>
    seo({
      path: "/roadmap",
      title: "Roadmap · What's shipped and what's next | OpenPing",
      description:
        "See what OpenPing ships today and what's coming next: WhatsApp automation, Instagram messaging and a developer SDK for the open-source WhatsApp workspace.",
    }),
  component: Roadmap,
})

// Shipped = in the app now. Next = planned, no dates promised.
type Item = { icon: IconName; title: string; text: string; tags: string[] }

const SHIPPED: Item[] = [
  { icon: "campaigns", title: "Campaigns", text: "Template sends to files or picked contacts with per-recipient reports.", tags: ["Scheduling", "Pause / resume", "Reminders", "Daily limit"] },
  { icon: "inbox", title: "Shared inbox", text: "Live conversations with the 24-hour reply window.", tags: ["Text", "Attachments", "Template replies", "Read ticks"] },
  { icon: "contacts", title: "Contacts", text: "One shared list built from your files.", tags: ["CSV / Excel", "De-duplication", "Opt-outs"] },
  { icon: "templates", title: "Templates", text: "No-code builder kept in sync with Meta.", tags: ["Live preview", "Meta review", "Quality"] },
  { icon: "shield", title: "Accounts", text: "Sign-in, roles and email verification.", tags: ["Cookie sessions", "Roles"] },
]

const NEXT: Item[] = [
  { icon: "flow", title: "Automation flows", text: "Keyword triggers, button replies, delays and hand-over to a person.", tags: [] },
  { icon: "camera", title: "Instagram DMs", text: "Instagram conversations alongside WhatsApp in the same inbox.", tags: [] },
  { icon: "users", title: "Team assignment", text: "Assign and resolve chats, and see who is handling what.", tags: [] },
  { icon: "code", title: "Public API and SDK", text: "A documented API and typed SDK for your own systems.", tags: [] },
  { icon: "mcp", title: "MCP server", text: "Let AI agents work your inbox and campaigns.", tags: [] },
  { icon: "tag", title: "Contact insights", text: "Tags, notes, order history and growth over time.", tags: [] },
]

function Roadmap() {
  return (
    <SiteLayout>
      <section className="grid gap-3 lg:grid-cols-12">
        <div className="flex flex-col justify-between gap-8 rounded-[24px] bg-[var(--op-panel)] p-6 sm:p-10 lg:col-span-7">
          <span className="w-fit rounded-2xl bg-[var(--op-card)] px-3 py-1.5 text-[12px] font-semibold text-[var(--op-ink-3)] shadow-[0_0_0_1px_var(--op-line)] sm:rounded-full">Roadmap · no dates promised</span>
          <div>
            <h1 className="op-display m-0 text-[40px] leading-[1.04] font-bold tracking-[-0.035em] text-balance min-[400px]:text-[46px] sm:text-[58px]">
              What's shipped, and <span className="text-[#C2410C]">what's next.</span>
            </h1>
            <p className="m-0 mt-5 max-w-lg text-[17px] leading-relaxed text-[var(--op-ink-3)]">
              If it's under Shipped, it's in the app today. Everything under Next is planned but not built yet.
            </p>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3 lg:col-span-5">
          <div className="op-flame flex flex-col justify-between gap-6 rounded-[24px] p-5 sm:p-6">
            <Glyph d={ICON.check} tone="white" size={38} />
            <span>
              <span className="op-display block text-[44px] leading-none font-semibold tracking-[-0.04em]">{SHIPPED.length}</span>
              <span className="mt-1 block text-[14px] text-[var(--op-peach)]">areas shipped</span>
            </span>
          </div>
          <div className="op-ember flex flex-col justify-between gap-6 rounded-[24px] p-5 sm:p-6">
            <Glyph d={ICON.flow} tone="dark" size={38} />
            <span>
              <span className="op-display block text-[44px] leading-none font-semibold tracking-[-0.04em]">{NEXT.length}</span>
              <span className="mt-1 block text-[14px] text-[#D6CCC6]">on the way</span>
            </span>
          </div>
          <a href="#shipped" className="col-span-2 flex items-center justify-between rounded-[24px] border border-[var(--op-line)] bg-[var(--op-card)] px-5 py-4 text-[15px] font-semibold text-[var(--op-ink)] no-underline hover:border-[#C2410C]">
            See everything
            <span className="flex size-9 items-center justify-center rounded-full border border-[var(--op-line-3)]">
              <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14M6 13l6 6 6-6" /></svg>
            </span>
          </a>
        </div>
      </section>

      <section id="shipped" aria-labelledby="shipped-title" className="flex scroll-mt-24 flex-col gap-3">
        <div className="flex items-center gap-3 px-1 pt-3">
          <span className="flex size-7 items-center justify-center rounded-full bg-[var(--op-ok-bg)]">
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-ok)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M20 6 9 17l-5-5" /></svg>
          </span>
          <h2 id="shipped-title" className="op-display m-0 text-[28px] font-bold tracking-[-0.02em]">Shipped</h2>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {SHIPPED.map((s, i) => (
            <div key={s.title} className={`flex flex-col gap-3 rounded-[24px] border border-[var(--op-line)] bg-[var(--op-card)] p-5 sm:p-6 ${i === 0 ? "lg:col-span-2" : ""}`}>
              <span className="flex items-center justify-between">
                <Glyph d={ICON[s.icon]} size={40} />
                <span className="rounded-md bg-[var(--op-ok-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]">Live</span>
              </span>
              <h3 className="op-display m-0 text-[22px] font-semibold tracking-[-0.02em]">{s.title}</h3>
              <p className="m-0 text-[14px] leading-relaxed text-[var(--op-muted)]">{s.text}</p>
              <span className="mt-auto flex flex-wrap gap-1.5 pt-1">
                {s.tags.map((t) => <span key={t} className="rounded-full bg-[var(--op-chip)] px-2.5 py-1 text-[12px] font-semibold text-[var(--op-ink-2)]">{t}</span>)}
              </span>
            </div>
          ))}
        </div>
      </section>

      <section aria-labelledby="next-title" className="op-ember flex flex-col gap-5 rounded-[24px] p-6 sm:p-8">
        <div className="flex items-center gap-3">
          <SoonChip />
          <h2 id="next-title" className="op-display m-0 text-[28px] font-bold tracking-[-0.02em]">Next</h2>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {NEXT.map((s) => (
            <div key={s.title} className="flex flex-col gap-3 rounded-[20px] bg-white/8 p-5 shadow-[inset_0_0_0_1px_rgba(255,255,255,0.08)]">
              <Glyph d={ICON[s.icon]} tone="dark" size={38} />
              <h3 className="m-0 text-[17px] font-semibold">{s.title}</h3>
              <p className="m-0 text-[14px] leading-relaxed text-[#D6CCC6]">{s.text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="flex flex-col items-stretch gap-5 rounded-[24px] bg-[var(--op-panel)] p-6 sm:flex-row sm:items-center sm:justify-between sm:p-8">
        <div>
          <h2 className="op-display m-0 text-[26px] leading-tight font-bold tracking-[-0.02em]">Use what's shipped today.</h2>
          <p className="m-0 mt-1.5 text-[14px] text-[var(--op-muted)]">Self-host OpenPing and connect your WhatsApp number.</p>
        </div>
        <Link to="/developers" className={`${sitePrimary} flex-none`}>Setup guide</Link>
      </section>
    </SiteLayout>
  )
}
