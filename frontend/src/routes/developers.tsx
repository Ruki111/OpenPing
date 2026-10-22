import { createFileRoute, Link } from "@tanstack/react-router"

import { Eyebrow, Panel, SiteLayout, SoonChip, sitePrimary } from "@/components/site"

export const Route = createFileRoute("/developers")({
  head: () => ({ meta: [{ title: "Developers · OpenPing" }] }),
  component: Developers,
})

// Mirrors README.md "Local setup"; keep the two in step.
const STEPS = [
  {
    title: "Copy the environment file and install the frontend",
    code: "cp api/.env.example api/.env\npnpm --dir frontend install --frozen-lockfile",
    note: "Needs Docker with Compose, Node.js 22 and the pnpm version pinned in frontend/package.json.",
  },
  {
    title: "Set a session secret",
    code: "openssl rand -hex 32",
    note: "Put the result in JWT_SECRET_KEY in api/.env. Leave the Meta values empty to connect WhatsApp in onboarding.",
  },
  {
    title: "Start everything",
    code: "docker compose up -d --build\ndocker compose ps",
    note: "The app runs on localhost:3000 and the API health check on localhost:8000/health.",
  },
  {
    title: "Create the first admin and connect WhatsApp",
    code: null,
    note: "Open the app and sign up. Signup closes once the first account exists. Then enter your Cloud API token, WABA ID, phone number ID and app secret in onboarding.",
  },
]

const STACK = [
  ["Frontend", "React, TypeScript, TanStack Start, Vite, Tailwind CSS"],
  ["API", "Python 3.12, FastAPI, SQLModel, asyncpg"],
  ["PostgreSQL", "Accounts, contacts, templates, campaign progress, inbox indexes"],
  ["RabbitMQ", "Durable campaign jobs, import batches and webhook intake"],
  ["ClickHouse", "Message content, event history and delivery reports"],
  ["Redis", "Upload audiences and their per-contact values"],
]

const WEBHOOK_FIELDS = [
  "messages",
  "user_preferences",
  "message_template_status_update",
  "message_template_quality_update",
  "message_template_components_update",
  "template_category_update",
]

function Code({ children }: { children: string }) {
  return (
    <pre className="m-0 overflow-x-auto rounded-2xl bg-[#171210] px-4 py-3.5 font-mono text-[13px] leading-relaxed text-[#F5F0EC]">
      {children.split("\n").map((line) => (
        <span key={line} className="block">
          <span className="text-[#FF9F5A] select-none">$ </span>
          {line}
        </span>
      ))}
    </pre>
  )
}

function Developers() {
  return (
    <SiteLayout>
      <Panel>
        <Eyebrow>Developers</Eyebrow>
        <h1 className="op-display m-0 max-w-3xl text-[44px] leading-[1.05] font-bold tracking-[-0.03em] sm:text-[56px]">
          Self-host OpenPing in <span className="text-[#C2410C]">a few commands</span>
        </h1>
        <p className="m-0 mt-5 max-w-2xl text-[17px] leading-relaxed text-[#57575B]">
          OpenPing runs as a set of Docker containers next to your own databases. You bring a WhatsApp Business number on Meta's
          Cloud API; everything else is in the Compose file.
        </p>
        <p className="m-0 mt-4 flex flex-wrap items-center gap-2 text-sm text-[#57575B]">
          Public source code on GitHub <SoonChip />
        </p>
      </Panel>

      <Panel tone="white">
        <h2 className="op-display m-0 text-[30px] leading-tight font-bold tracking-[-0.02em]">Local setup</h2>
        <ol className="m-0 mt-8 flex list-none flex-col gap-5 p-0">
          {STEPS.map((s, i) => (
            <li key={s.title} className="grid gap-3 sm:grid-cols-[40px_1fr]">
              <span className="op-display flex size-10 items-center justify-center rounded-full bg-[#141414] text-base font-semibold text-white">{i + 1}</span>
              <div className="flex min-w-0 flex-col gap-2.5">
                <h3 className="m-0 pt-2 text-lg font-semibold">{s.title}</h3>
                {s.code && <Code>{s.code}</Code>}
                <p className="m-0 text-sm leading-relaxed text-[#57575B]">{s.note}</p>
              </div>
            </li>
          ))}
        </ol>
      </Panel>

      <div className="grid gap-3 lg:grid-cols-2">
        <Panel tone="white" className="py-10 sm:py-12">
          <h2 className="op-display m-0 text-[26px] leading-tight font-bold tracking-[-0.02em]">Receiving messages</h2>
          <p className="m-0 mt-3 text-sm leading-relaxed text-[#57575B]">
            Delivery reports, replies and template reviews come from Meta webhooks, so the API needs a public HTTPS address at{" "}
            <code className="rounded bg-[#F4F4F2] px-1.5 py-0.5 font-mono text-[12px]">/webhooks/whatsapp</code>. Localhost alone can't
            receive them; use a tunnel while developing. Subscribe your app to these fields:
          </p>
          <ul className="m-0 mt-4 flex list-none flex-wrap gap-2 p-0">
            {WEBHOOK_FIELDS.map((f) => (
              <li key={f} className="rounded-lg bg-[#FFF5EE] px-2.5 py-1 font-mono text-[12px] text-[#9A3412]">{f}</li>
            ))}
          </ul>
        </Panel>

        <Panel tone="white" className="py-10 sm:py-12">
          <h2 className="op-display m-0 text-[26px] leading-tight font-bold tracking-[-0.02em]">What it runs on</h2>
          <dl className="m-0 mt-4 flex flex-col">
            {STACK.map(([k, v]) => (
              <div key={k} className="grid grid-cols-[110px_1fr] gap-3 border-b border-[#F1F1EF] py-2.5 text-sm last:border-b-0">
                <dt className="font-semibold">{k}</dt>
                <dd className="m-0 text-[#57575B]">{v}</dd>
              </div>
            ))}
          </dl>
        </Panel>
      </div>

      <Panel tone="dark" className="grid gap-6 lg:grid-cols-2">
        <div className="flex flex-col gap-3">
          <span className="w-fit"><SoonChip /></span>
          <h2 className="op-display m-0 text-[30px] leading-tight font-bold tracking-[-0.02em]">Public API and SDK</h2>
          <p className="m-0 text-[15px] leading-relaxed text-[#D6CCC6]">
            A documented API and a typed SDK, so you can sync contacts and trigger campaigns from your own systems.
          </p>
        </div>
        <div className="flex flex-col gap-3">
          <span className="w-fit"><SoonChip /></span>
          <h2 className="op-display m-0 text-[30px] leading-tight font-bold tracking-[-0.02em]">MCP server</h2>
          <p className="m-0 text-[15px] leading-relaxed text-[#D6CCC6]">Let AI agents read your inbox and run campaigns through the Model Context Protocol.</p>
        </div>
        <Link to="/roadmap" className={`${sitePrimary} w-fit`}>Follow the roadmap</Link>
      </Panel>
    </SiteLayout>
  )
}
