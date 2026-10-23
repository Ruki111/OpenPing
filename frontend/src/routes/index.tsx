import { createFileRoute, Link } from "@tanstack/react-router"

import { CampaignsCard, ContactsCard, DeliveryCard, InboxCard, SelfHostCard, StepsCard, TemplatesCard } from "@/components/site-cards"
import { SITE_URL, seo } from "@/lib/seo"
import { SiteLayout, sitePrimary } from "@/components/site"

export const Route = createFileRoute("/")({
  ssr: true,
  head: () => ({
    ...seo({ path: "/", title: TITLE, description: DESCRIPTION }),
    scripts: [{ type: "application/ld+json", children: JSON.stringify(STRUCTURED_DATA) }],
  }),
  component: Home,
})

const TITLE = "OpenPing · Open-source WhatsApp shared inbox and broadcasts"
const DESCRIPTION =
  "Self-hosted WhatsApp workspace on the official Cloud API: template broadcasts, a shared team inbox, contact imports and delivery tracking. Apache 2.0."

// Answers to what people search before trying OpenPing. Keep every answer true to the README.
const FAQ: [string, string][] = [
  [
    "What is OpenPing?",
    "An open-source WhatsApp workspace for businesses. Send template broadcasts, answer customers together in a shared team inbox, import contacts and manage message templates, all on Meta's official WhatsApp Cloud API.",
  ],
  [
    "Is OpenPing free?",
    "Yes. OpenPing is open source under the Apache 2.0 licence and you run it on your own server. Meta's own WhatsApp messaging charges still apply to your business account.",
  ],
  [
    "Does it use the official WhatsApp Business API?",
    "Yes. OpenPing talks to the WhatsApp Business Cloud API from Meta, not WhatsApp Web, so broadcasts use Meta-approved templates and delivery and read receipts come from Meta's own webhooks.",
  ],
  [
    "What do I need to get started?",
    "A server with Docker, a WhatsApp Business Account with a phone number in Meta, and an HTTPS address Meta can send webhooks to. After you sign up, onboarding walks you through the Meta credentials.",
  ],
  [
    "Where is my data stored?",
    "On your own server, in your own PostgreSQL, ClickHouse and Redis databases. Contacts and message history never pass through a third-party service besides Meta.",
  ],
  [
    "Can I import my existing contacts?",
    "Yes. Upload a CSV or Excel (.xlsx) file, map its columns, and OpenPing imports the rows in the background, removes duplicate phone numbers and opts out anyone who replies STOP.",
  ],
]

// Tells search engines what OpenPing is (schema.org). No ratings: only facts that are true today.
const STRUCTURED_DATA = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "Organization",
      "@id": `${SITE_URL}/#organization`,
      name: "OpenPing",
      url: SITE_URL,
      logo: `${SITE_URL}/apple-touch-icon.png`,
      sameAs: ["https://github.com/Ruki111/OpenPing"],
    },
    {
      "@type": "WebSite",
      "@id": `${SITE_URL}/#website`,
      name: "OpenPing",
      url: SITE_URL,
      publisher: { "@id": `${SITE_URL}/#organization` },
    },
    {
      "@type": "SoftwareApplication",
      name: "OpenPing",
      url: SITE_URL,
      description: DESCRIPTION,
      applicationCategory: "BusinessApplication",
      operatingSystem: "Linux, macOS, Windows (Docker)",
      image: `${SITE_URL}/og-image.png`,
      license: "https://www.apache.org/licenses/LICENSE-2.0",
      featureList: [
        "WhatsApp template broadcasts with scheduling",
        "Shared team inbox with live updates",
        "CSV and Excel contact imports with opt-out handling",
        "Template builder with Meta approval",
        "Delivery reports from WhatsApp Cloud API webhooks",
      ],
      offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
      publisher: { "@id": `${SITE_URL}/#organization` },
    },
  ],
}

function Home() {
  return (
    <SiteLayout>
      <section className="grid gap-3 md:grid-cols-2 lg:grid-cols-12">
        <div className="flex flex-col justify-between gap-8 rounded-[24px] bg-[var(--op-panel)] p-6 sm:p-10 md:col-span-2 lg:col-span-7">
          <span className="w-fit rounded-2xl bg-[var(--op-card)] px-3 py-1.5 text-[12px] font-semibold text-[var(--op-ink-3)] shadow-[0_0_0_1px_var(--op-line)] sm:rounded-full">
            Self-hosted · Official WhatsApp Cloud API
          </span>
          <div>
            <h1 className="op-display m-0 text-[40px] leading-[1.04] font-bold tracking-[-0.035em] text-balance min-[400px]:text-[46px] sm:text-[64px]">
              Every WhatsApp conversation, <span className="text-[#C2410C]">in one place.</span>
            </h1>
            <p className="m-0 mt-5 max-w-lg text-[17px] leading-relaxed text-[var(--op-ink-3)]">
              Campaigns, a shared inbox, contacts and templates in one workspace you run yourself.
            </p>
          </div>
          <div className="flex flex-col gap-3 sm:flex-row">
            <Link to="/developers" className={sitePrimary}>
              <span className="-ml-3 flex size-8 items-center justify-center rounded-full bg-white/18">
                <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-card)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
              </span>
              Self-host OpenPing
            </Link>
            <Link to="/login" className="inline-flex min-h-12 items-center justify-center rounded-full border-[1.5px] border-[var(--op-rust)] px-6 text-[15px] font-semibold text-[var(--op-rust)] no-underline hover:bg-[var(--op-peach-2)]">
              Sign in
            </Link>
          </div>
        </div>
        <CampaignsCard className="md:col-span-2 lg:col-span-5" />
      </section>

      <section className="grid gap-3 md:grid-cols-2 lg:grid-cols-12">
        <h2 className="sr-only">What's inside</h2>
        <InboxCard className="md:col-span-2 lg:col-span-5" />
        <ContactsCard className="lg:col-span-4" />
        <DeliveryCard className="lg:col-span-3" />
      </section>

      <section className="grid gap-3 md:grid-cols-2 lg:grid-cols-12">
        <h2 className="sr-only">Getting started</h2>
        <TemplatesCard className="lg:col-span-4" />
        <StepsCard className="lg:col-span-4" />
        <SelfHostCard className="md:col-span-2 lg:col-span-4" />
      </section>

      <section className="rounded-[24px] bg-[var(--op-panel)] p-6 sm:p-10">
        <h2 className="op-display m-0 text-[28px] leading-tight font-bold tracking-[-0.02em] sm:text-[40px]">Questions</h2>
        <div className="mt-6 flex flex-col gap-2">
          {FAQ.map(([q, a]) => (
            // Native disclosure: answers stay in the HTML for crawlers, no JS needed to open them.
            <details key={q} className="group rounded-2xl bg-[var(--op-card)] px-5 py-4 shadow-[0_0_0_1px_var(--op-line)]">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-4 text-[16px] font-semibold text-[var(--op-ink)] [&::-webkit-details-marker]:hidden">
                <h3 className="m-0 text-[16px] font-semibold">{q}</h3>
                <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="2" strokeLinecap="round" className="flex-none transition-transform group-open:rotate-45"><path d="M12 5v14M5 12h14" /></svg>
              </summary>
              <p className="m-0 mt-3 max-w-3xl text-[15px] leading-relaxed text-[var(--op-ink-3)]">{a}</p>
            </details>
          ))}
        </div>
      </section>

      <section className="op-ember flex flex-col items-stretch gap-6 rounded-[24px] p-6 sm:flex-row sm:items-center sm:justify-between sm:p-10">
        <div>
          <h2 className="op-display m-0 text-[28px] leading-tight font-bold tracking-[-0.02em] sm:text-[40px]">
            Automation, Instagram and an SDK <span className="text-[#FFB27A]">are next.</span>
          </h2>
          <p className="m-0 mt-2 text-[15px] text-[#D6CCC6]">See what's shipped and what's coming.</p>
        </div>
        <Link to="/roadmap" className="inline-flex min-h-12 flex-none items-center justify-center rounded-full bg-[var(--op-card)] px-6 text-[15px] font-semibold text-[var(--op-ink)] no-underline">Roadmap</Link>
      </section>
    </SiteLayout>
  )
}
