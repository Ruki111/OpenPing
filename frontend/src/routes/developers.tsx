import { createFileRoute, Link } from "@tanstack/react-router"

import { seo } from "@/lib/seo"
import { SiteLayout, SoonChip, sitePrimary } from "@/components/site"
import { Glyph, ICON, type IconName } from "@/components/site-cards"

export const Route = createFileRoute("/developers")({
  ssr: true,
  head: () =>
    seo({
      path: "/developers",
      title: "Self-host OpenPing · Docker setup for the WhatsApp Cloud API",
      description:
        "Run OpenPing on your own server with Docker Compose, then connect your WhatsApp Business number through Meta's official Cloud API. Open source.",
    }),
  component: Developers,
})

// Everything here mirrors README.md and docker-compose.yml; keep them in step.

const STEPS: { icon: IconName; title: string; code: string[]; note: string }[] = [
  { icon: "box", title: "Prepare", code: ["cp api/.env.example api/.env", "pnpm --dir frontend install --frozen-lockfile"], note: "Docker with Compose, Node.js 22 and the pinned pnpm." },
  { icon: "key", title: "Add two secrets", code: ["openssl rand -hex 32", "openssl rand -hex 32"], note: "Paste one into JWT_SECRET_KEY and the other into CREDENTIALS_ENCRYPTION_KEY in api/.env." },
  { icon: "terminal", title: "Start it", code: ["docker compose up -d --build"], note: "Builds and starts every service in the background." },
  { icon: "users", title: "Sign up and connect", code: [], note: "Create the first admin, then add your WhatsApp credentials in onboarding." },
]

const PORTS = [
  ["App", "localhost:3000"],
  ["API health", "localhost:8000/health"],
  ["RabbitMQ admin", "localhost:15672"],
]

const SERVICES: { icon: IconName; name: string; job: string }[] = [
  { icon: "db", name: "PostgreSQL", job: "Accounts, contacts, templates, campaign progress" },
  { icon: "layers", name: "RabbitMQ", job: "Campaign jobs, import batches, webhook intake" },
  { icon: "chart", name: "ClickHouse", job: "Message history and delivery reports" },
  { icon: "bolt", name: "Redis", job: "Upload audiences and per-contact values" },
]

const SETTINGS = [
  ["META_CREDENTIALS_SOURCE", "auto, database or environment"],
  ["PUBLIC_API_URL", "Public API origin shown during webhook setup"],
  ["DEFAULT_COUNTRY_CODE", "Prefix for imported local numbers"],
  ["BROADCAST_RATE_LIMIT", "Lower the sending rate; 0 follows Meta"],
  ["INBOX_REPLIES_ENABLED", "Turn on replies from the inbox"],
  ["INBOX_MEDIA_ENABLED", "Turn on attachments in the inbox"],
]

const WEBHOOK_FIELDS = [
  "messages",
  "user_preferences",
  "message_template_status_update",
  "message_template_quality_update",
  "message_template_components_update",
  "template_category_update",
]

const card = "rounded-[24px] border border-[var(--op-line)] bg-[var(--op-card)] p-5 sm:p-6"
const h2 = "op-display m-0 text-[24px] leading-tight font-semibold tracking-[-0.02em]"

function Terminal() {
  return (
    <div className="op-ember flex flex-col overflow-hidden rounded-[24px] lg:col-span-6">
      <div className="flex items-center gap-2 border-b border-white/10 px-5 py-3.5">
        <span className="size-3 rounded-full bg-[#FF7A6E]" />
        <span className="size-3 rounded-full bg-[#F5C454]" />
        <span className="size-3 rounded-full bg-[#4ADE80]" />
        <span className="ml-2 font-mono text-[12px] text-[#D6CCC6]">~/openping</span>
      </div>
      <pre className="m-0 flex-1 overflow-x-auto px-5 py-5 font-mono text-[13px] leading-[1.9] text-[#F5F0EC] sm:text-[14px]">
        <span className="text-[#8A7F78]"># 1. environment and frontend deps</span>{"\n"}
        <span className="text-[#FF9F5A]">$ </span>cp api/.env.example api/.env{"\n"}
        <span className="text-[#FF9F5A]">$ </span>pnpm --dir frontend install --frozen-lockfile{"\n\n"}
        <span className="text-[#8A7F78]"># 2. JWT_SECRET_KEY, then CREDENTIALS_ENCRYPTION_KEY</span>{"\n"}
        <span className="text-[#FF9F5A]">$ </span>openssl rand -hex 32{"\n"}
        <span className="text-[#FF9F5A]">$ </span>openssl rand -hex 32{"\n\n"}
        <span className="text-[#8A7F78]"># 3. everything up</span>{"\n"}
        <span className="text-[#FF9F5A]">$ </span>docker compose up -d --build{"\n"}
        <span className="text-[#4ADE80]">✓</span> app on <span className="text-[#FFB27A]">localhost:3000</span>
      </pre>
    </div>
  )
}

function Box({ icon, name, sub, tone = "white" }: { icon: IconName; name: string; sub: string; tone?: "white" | "flame" | "dark" }) {
  const bg = tone === "flame" ? "op-flame text-white" : tone === "dark" ? "bg-[var(--op-solid)] text-white" : "bg-[var(--op-panel)] text-[var(--op-ink)]"
  return (
    <div className={`flex items-center gap-3 rounded-2xl px-3.5 py-3 ${bg}`}>
      <Glyph d={ICON[icon]} tone={tone === "white" ? "peach" : "white"} size={34} />
      <span className="min-w-0">
        <span className="block text-[14px] font-semibold">{name}</span>
        <span className={`block text-[12px] ${tone === "white" ? "text-[var(--op-muted)]" : "text-white/75"}`}>{sub}</span>
      </span>
    </div>
  )
}

function Down() {
  return (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mx-auto">
      <path d="M12 5v14M6 13l6 6 6-6" />
    </svg>
  )
}

function Developers() {
  return (
    <SiteLayout>
      <section className="grid gap-3 lg:grid-cols-12">
        <div className="flex flex-col justify-between gap-8 rounded-[24px] bg-[var(--op-panel)] p-6 sm:p-10 lg:col-span-6">
          <span className="w-fit rounded-2xl bg-[var(--op-card)] px-3 py-1.5 text-[12px] font-semibold text-[var(--op-ink-3)] shadow-[0_0_0_1px_var(--op-line)] sm:rounded-full">Developers · self-hosting</span>
          <div>
            <h1 className="op-display m-0 text-[40px] leading-[1.04] font-bold tracking-[-0.035em] text-balance min-[400px]:text-[46px] sm:text-[58px]">
              Up and running in <span className="text-[#C2410C]">a few commands.</span>
            </h1>
            <p className="m-0 mt-5 max-w-lg text-[17px] leading-relaxed text-[var(--op-ink-3)]">
              OpenPing runs as Docker containers next to your own databases. You bring a WhatsApp Business number on Meta's Cloud
              API; the Compose file brings the rest.
            </p>
          </div>
          <div className="flex flex-wrap gap-2 text-[12px] font-semibold">
            <span className="rounded-full bg-[var(--op-card)] px-3 py-1.5 shadow-[0_0_0_1px_var(--op-line)]">Docker Compose</span>
            <span className="rounded-full bg-[var(--op-card)] px-3 py-1.5 shadow-[0_0_0_1px_var(--op-line)]">Apache 2.0</span>
            <span className="flex items-center gap-2 rounded-full bg-[var(--op-card)] py-1.5 pr-1.5 pl-3 shadow-[0_0_0_1px_var(--op-line)]">Source on GitHub <SoonChip /></span>
          </div>
        </div>
        <Terminal />
      </section>

      <section aria-label="Setup steps" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map((s, i) => (
          <div key={s.title} className={`${card} flex min-w-0 flex-col gap-3`}>
            <span className="flex items-center justify-between">
              <Glyph d={ICON[s.icon]} size={38} />
              <span className={`op-display flex size-9 items-center justify-center rounded-full text-[15px] font-semibold text-white ${i === 3 ? "bg-[#C2410C]" : "bg-[var(--op-solid)]"}`}>{i + 1}</span>
            </span>
            <h2 className="m-0 text-[17px] font-semibold">{s.title}</h2>
            <p className="m-0 text-[14px] leading-relaxed text-[var(--op-muted)]">{s.note}</p>
            {s.code.length > 0 && (
              <code className="mt-auto block overflow-x-auto rounded-xl bg-[var(--op-chip)] px-3 py-2 font-mono text-[12px] whitespace-pre text-[var(--op-ink-2)]">{s.code.join("\n")}</code>
            )}
          </div>
        ))}
      </section>

      <section className="grid gap-3 lg:grid-cols-12">
        <div className={`${card} flex flex-col gap-5 lg:col-span-7`}>
          <div>
            <h2 className={h2}>How it fits together</h2>
            <p className="m-0 mt-1.5 text-[14px] text-[var(--op-muted)]">Services from docker-compose.yml.</p>
          </div>
          <div className="grid gap-2">
            <div className="grid gap-2 sm:grid-cols-2">
              <Box icon="globe" name="Meta Cloud API" sub="Sends messages, posts webhooks" tone="dark" />
              <Box icon="phone" name="App" sub="React dashboard · port 3000" />
            </div>
            <Down />
            <Box icon="code" name="API and workers" sub="FastAPI · campaigns, inbox, webhooks · port 8000" tone="flame" />
            <Down />
            <div className="grid gap-2 sm:grid-cols-2">
              {SERVICES.map((s) => <Box key={s.name} icon={s.icon} name={s.name} sub={s.job} />)}
            </div>
          </div>
        </div>

        <div className="flex flex-col gap-3 lg:col-span-5">
          <div className={`${card} flex flex-col gap-3`}>
            <h2 className={h2}>Local addresses</h2>
            <ul className="m-0 flex list-none flex-col p-0">
              {PORTS.map(([k, v]) => (
                <li key={k} className="flex items-center justify-between gap-3 border-b border-[var(--op-chip)] py-2.5 text-[14px] last:border-b-0">
                  <span className="font-semibold">{k}</span>
                  <code className="rounded-lg bg-[var(--op-peach-2)] px-2 py-1 font-mono text-[12px] text-[var(--op-rust)]">{v}</code>
                </li>
              ))}
            </ul>
          </div>
          <div className={`${card} flex flex-1 flex-col gap-3`}>
            <span className="flex items-center gap-3">
              <Glyph d={ICON.shield} size={38} />
              <h2 className={h2}>Receiving messages</h2>
            </span>
            <p className="m-0 text-[14px] leading-relaxed text-[var(--op-muted)]">
              Meta needs a public HTTPS address at{" "}
              <code className="rounded bg-[var(--op-chip)] px-1.5 py-0.5 font-mono text-[12px]">/webhooks/whatsapp</code>. Use a tunnel while
              developing. Subscribe these fields:
            </p>
            <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
              {WEBHOOK_FIELDS.map((f) => (
                <li key={f} className="rounded-lg bg-[var(--op-peach-2)] px-2 py-1 font-mono text-[11px] text-[var(--op-rust)]">{f}</li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      <section className="grid gap-3 lg:grid-cols-12">
        <div className={`${card} flex flex-col gap-4 lg:col-span-7`}>
          <span className="flex items-center gap-3">
            <Glyph d={ICON.settings} size={38} />
            <h2 className={h2}>Settings worth knowing</h2>
          </span>
          <dl className="m-0 grid gap-2 sm:grid-cols-2">
            {SETTINGS.map(([k, v]) => (
              <div key={k} className="rounded-2xl bg-[var(--op-panel)] p-3.5">
                <dt className="font-mono text-[12px] font-semibold break-all text-[var(--op-ink)]">{k}</dt>
                <dd className="m-0 mt-1 text-[13px] text-[var(--op-muted)]">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="m-0 text-[13px] text-[var(--op-muted)]">
            Full list in <code className="font-mono">api/.env.example</code>. Recreate the api service after changing them.
          </p>
        </div>

        <div className="grid gap-3 lg:col-span-5">
          {[
            { icon: "code" as IconName, title: "Public API and SDK", text: "A documented API and typed SDK to sync contacts and trigger campaigns from your systems." },
            { icon: "mcp" as IconName, title: "MCP server", text: "Let AI agents read your inbox and run campaigns through the Model Context Protocol." },
          ].map((x) => (
            <div key={x.title} className="op-ember flex flex-col gap-3 rounded-[24px] p-5 sm:p-6">
              <span className="flex items-center justify-between">
                <Glyph d={ICON[x.icon]} tone="dark" size={38} />
                <SoonChip />
              </span>
              <h2 className="op-display m-0 text-[22px] font-semibold tracking-[-0.02em]">{x.title}</h2>
              <p className="m-0 text-[14px] leading-relaxed text-[#D6CCC6]">{x.text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="flex flex-col items-stretch gap-5 rounded-[24px] bg-[var(--op-panel)] p-6 sm:flex-row sm:items-center sm:justify-between sm:p-8">
        <div>
          <h2 className="op-display m-0 text-[26px] leading-tight font-bold tracking-[-0.02em]">Running? Connect your number.</h2>
          <p className="m-0 mt-1.5 text-[14px] text-[var(--op-muted)]">Sign in and onboarding walks you through the Meta credentials.</p>
        </div>
        <Link to="/login" className={`${sitePrimary} flex-none`}>Sign in</Link>
      </section>
    </SiteLayout>
  )
}
