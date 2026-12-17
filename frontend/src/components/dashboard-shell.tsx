import { allTemplates } from "@/lib/all-templates"
import { useEffect, useRef, useState } from "react"
import { Link, useNavigate, useRouteContext, useRouterState } from "@tanstack/react-router"

import { resetAnalytics } from "@/lib/analytics"
import { API } from "@/lib/api"
import { Logo } from "@/components/logo"
import { Avatar } from "@/components/op"
import { ThemeToggle } from "@/components/theme-toggle"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

// Stroke icons drawn for the dashboard design (24px grid).
const ICON = {
  overview: "M5.5 3.5h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2zM15.5 3.5h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2zM5.5 13.5h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2zM17 13.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7z",
  inbox: "M6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-1A2.5 2.5 0 0 1 4 14.5v-8A2.5 2.5 0 0 1 6.5 4zM8.5 9.5h7M8.5 12.5h4",
  contacts: "M9.5 5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM3.5 19.5c.8-3.2 3.2-5 6-5s5.2 1.8 6 5M16 5.5a3 3 0 0 1 0 6M17.5 14.8c1.7.6 2.7 2.2 3 4.7",
  automation: "M5.5 3.5h2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM16.5 14.5h2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM6.5 9.5v2a3 3 0 0 0 3 3h5M17.5 3.5a3 3 0 1 1 0 6 3 3 0 0 1 0-6z",
  campaigns: "M4 10.5v3A1.5 1.5 0 0 0 5.5 15H8l7 4V5L8 9H5.5A1.5 1.5 0 0 0 4 10.5zM18.5 9.5a3.5 3.5 0 0 1 0 5",
  templates: "M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4",
  settings: "M12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6zM12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M6 18l1.4-1.4M16.6 7.4 18 6",
  team: "M12 5.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM6 8a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM18 8a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM8 19c.5-2.8 2-4.3 4-4.3s3.5 1.5 4 4.3M2.5 18c.4-2 1.6-3.2 3.3-3.2M21.5 18c-.4-2-1.6-3.2-3.3-3.2",
  numbers: "M12 3.5a8.5 8.5 0 0 1 7.4 12.7l1.1 4.3-4.4-1.1A8.5 8.5 0 1 1 12 3.5zM9 9.2c.3 2.6 2.4 5 5.3 5.6l1-1.4-1.9-1-1 .8a4 4 0 0 1-2-2l.8-1-1-1.9z",
  billing: "M6 3.5h12v17l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3-2 1.3zM9 8h6M9 11.5h6M9 15h4",
  lock: "M7 10.5V8a5 5 0 0 1 10 0v2.5M6.5 10.5h11a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 19v-7a1.5 1.5 0 0 1 1.5-1.5z",
  next: "M12 3.5l1.8 5.2 5.2 1.8-5.2 1.8-1.8 5.2-1.8-5.2-5.2-1.8 5.2-1.8zM18.5 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z",
}

type Item = { id: keyof typeof ICON; label: string; to?: string }

const MENU: Item[] = [
  { id: "overview", label: "Overview", to: "/dashboard" },
  { id: "inbox", label: "Inbox", to: "/dashboard/inbox" },
  { id: "contacts", label: "Contacts", to: "/dashboard/contacts" },
  { id: "automation", label: "Automation", to: "/dashboard/automation" },
  { id: "campaigns", label: "Campaigns", to: "/dashboard/broadcasts" },
  { id: "templates", label: "Templates", to: "/dashboard/templates" },
]
const GENERAL: (Item & { to: string })[] = [
  { id: "settings", label: "Settings", to: "/dashboard/settings" },
]
// Shown locked so self-hosters know these pages exist in the Enterprise Edition.
const ENTERPRISE: Item[] = [
  { id: "team", label: "Team" },
  { id: "numbers", label: "WhatsApp accounts" },
  { id: "billing", label: "Billing" },
]

function Icon({ d, active }: { d: string; active?: boolean }) {
  return (
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill={active ? "var(--op-peach)" : "none"} stroke={active ? "#C2410C" : "var(--op-muted-2)"} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="flex-none">
      <path d={d} />
    </svg>
  )
}

function Sidebar() {
  const [open, setOpen] = useState(false)
  const path = useRouterState({ select: (s) => s.location.pathname })
  const isActive = (to: string) => (to === "/dashboard" ? path === "/dashboard" || path === "/dashboard/" : path.startsWith(to))

  const row = "relative flex min-h-[42px] items-center gap-3 rounded-xl px-4 text-[15px] no-underline"
  const label = (text: string) => (
    <div className="px-4 pb-2 text-xs font-semibold text-[var(--op-muted)] transition-opacity duration-200" style={{ opacity: open ? 1 : 0 }}>
      {text}
    </div>
  )

  return (
    <div className="sticky top-3 z-30 hidden h-[calc(100dvh-24px)] w-[76px] flex-none self-start md:block">
      <nav
        aria-label="Primary"
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        // Keyboard focus only: a clicked link keeps focus, and the browser refocuses it when the
        // window is reactivated, which would reopen the rail with no mouse over it to close it.
        onFocus={(e) => e.target.matches(":focus-visible") && setOpen(true)}
        onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}
        className="absolute inset-y-0 left-0 z-20 flex flex-col gap-0.5 overflow-x-hidden overflow-y-auto [scrollbar-width:none] whitespace-nowrap rounded-3xl bg-[var(--op-panel)] px-3 pt-5 pb-3.5 transition-[width,box-shadow] duration-[240ms] ease-[cubic-bezier(.2,.8,.2,1)]"
        style={{ width: open ? 236 : 76, boxShadow: open ? "0 18px 40px rgba(20,20,20,0.14), 0 0 0 1px rgba(20,20,20,0.04)" : "none" }}
      >
        <Link to="/dashboard" className="flex items-center gap-2.5 pb-[22px] pl-[9px] text-[var(--op-ink)] no-underline">
          <Logo />
          {open && <span className="op-display text-xl font-bold tracking-[-0.035em]">OpenPing</span>}
        </Link>

        {label("Menu")}
        {MENU.map((n) => {
          const on = isActive(n.to!)
          return (
            <Link
              key={n.id}
              to={n.to}
              aria-label={open ? undefined : n.label}
              title={open ? undefined : n.label}
              className={`${row} ${on ? "font-semibold text-[var(--op-ink)]" : "font-medium text-[var(--op-muted)] hover:text-[var(--op-ink)]"}`}
            >
              <span className="absolute -left-3 top-[9px] h-6 w-1 rounded-r" style={{ background: on ? "#E2560F" : "transparent" }} />
              <Icon d={ICON[n.id]} active={on} />
              {open && <span className="flex-1">{n.label}</span>}
            </Link>
          )
        })}

        <div className="pt-[22px]">{label("General")}</div>
        {GENERAL.map((n) => (
          <Link
            key={n.id}
            to={n.to}
            aria-label={open ? undefined : n.label}
            title={open ? undefined : n.label}
            className={`${row} ${isActive(n.to) ? "font-semibold text-[var(--op-ink)]" : "font-medium text-[var(--op-muted)] hover:text-[var(--op-ink)]"}`}
          >
            <span className="absolute -left-3 top-[9px] h-6 w-1 rounded-r" style={{ background: isActive(n.to) ? "#E2560F" : "transparent" }} />
            <Icon d={ICON[n.id]} active={isActive(n.to)} />
            {open && <span className="flex-1">{n.label}</span>}
          </Link>
        ))}
        <div className="pt-4">{label("Enterprise Edition only")}</div>
        {ENTERPRISE.map((n) => (
          <div
            key={n.id}
            aria-disabled="true"
            aria-label={`${n.label}, available in the Enterprise Edition`}
            title={`${n.label}: available in the Enterprise Edition`}
            className={`${row} cursor-not-allowed font-medium text-[var(--op-muted)] opacity-55`}
          >
            <Icon d={ICON[n.id]} />
            {open && (
              <>
                <span className="flex-1">{n.label}</span>
                <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="flex-none"><path d={ICON.lock} /></svg>
              </>
            )}
          </div>
        ))}

        <div className="min-h-5 flex-1" />
        <Link
          to="/roadmap"
          aria-label={open ? undefined : "What's next on the roadmap"}
          title={open ? undefined : "What's next"}
          className={`op-ember flex flex-none no-underline ${open ? "flex-col gap-1.5 rounded-[20px] px-4 pt-[18px] pb-4 whitespace-normal" : "size-12 items-center justify-center self-center rounded-2xl"}`}
        >
          <span className={`flex items-center justify-center ${open ? "size-[30px] rounded-full bg-white/12" : ""}`}>
            <svg aria-hidden="true" width={open ? 16 : 18} height={open ? 16 : 18} viewBox="0 0 24 24" fill="none" stroke="#FFB27A" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICON.next} /></svg>
          </span>
          {open && (
            <>
              <div className="op-display mt-1 text-lg leading-tight font-semibold tracking-[-0.02em]">What's next<br />for OpenPing</div>
              <div className="text-xs leading-snug text-[#D6CCC6]">See what's shipped and what's coming.</div>
              <span className="mt-2 flex min-h-[38px] items-center justify-center rounded-full bg-white/12 text-[13px] font-semibold">View roadmap</span>
            </>
          )}
        </Link>
      </nav>
    </div>
  )
}

// Pages, settings and actions the top-bar search jumps to; `words` are extra terms that also match.
const SHORTCUTS: { label: string; sub: string; words: string; to: string; hash?: string }[] = [
  { label: "Overview", sub: "Page", words: "home dashboard stats", to: "/dashboard" },
  { label: "Inbox", sub: "Page", words: "conversations chats messages replies", to: "/dashboard/inbox" },
  { label: "Contacts", sub: "Page", words: "crm people customers audience", to: "/dashboard/contacts" },
  { label: "Automation", sub: "Page", words: "flows chatbot bot workflows", to: "/dashboard/automation" },
  { label: "Campaigns", sub: "Page", words: "broadcasts bulk send", to: "/dashboard/broadcasts" },
  { label: "Templates", sub: "Page", words: "message templates meta", to: "/dashboard/templates" },
  { label: "Settings", sub: "Page", words: "account preferences", to: "/dashboard/settings" },
  { label: "Profile", sub: "Settings", words: "name email phone account edit", to: "/dashboard/settings", hash: "profile" },
  { label: "Password", sub: "Settings", words: "change security login", to: "/dashboard/settings", hash: "password" },
  { label: "Signed-in devices", sub: "Settings", words: "sessions log out logout security", to: "/dashboard/settings", hash: "devices" },
  { label: "API tokens", sub: "Settings", words: "api sdk token key developer python typescript rust go golang php", to: "/dashboard/settings", hash: "tokens" },
  { label: "Business details", sub: "Settings", words: "company organisation organization website address time zone timezone", to: "/dashboard/settings", hash: "business" },
  { label: "WhatsApp connection", sub: "Settings", words: "number token meta waba connect", to: "/dashboard/settings", hash: "whatsapp" },
  { label: "New template", sub: "Templates", words: "create add", to: "/dashboard/templates/new" },
  { label: "New campaign", sub: "Campaigns", words: "create broadcast send bulk", to: "/dashboard/broadcasts/new" },
]

type Hit = { id: string; group: string; label: string; sub?: string; go: () => void }
type Named = { id: string; name: string }

const matches = (text: string, q: string) => q.toLowerCase().split(/\s+/).every((w) => text.toLowerCase().includes(w))
const get = (path: string) => fetch(`${API}${path}`, { credentials: "include" }).then((r) => (r.ok ? r.json() : null)).catch(() => null)

function GlobalSearch() {
  const navigate = useNavigate()
  const input = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState("")
  const [open, setOpen] = useState(false)
  const [found, setFound] = useState<{ q: string; hits: Hit[] }>({ q: "", hits: [] })
  // Tracked by id, not position: records arriving later would shift a highlighted row.
  const [activeId, setActiveId] = useState("")
  // Templates, campaigns and flows have no server search; their lists load once per focus and filter here.
  const lists = useRef<Promise<[{ templates?: Named[] } | null, { broadcasts?: (Named & { template_name: string })[] } | null, Named[] | null]> | null>(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        input.current?.focus()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])

  const q = query.trim()
  // Records are searched once typing pauses.
  useEffect(() => {
    if (!q) return
    let live = true
    const timer = setTimeout(async () => {
      const enc = encodeURIComponent(q)
      lists.current ??= Promise.all([allTemplates<Named>().then((templates) => ({ templates })).catch(() => null), get("/broadcasts?limit=200"), get("/flows")])
      const [contacts, inbox, [templates, campaigns, flows]] = await Promise.all([get(`/contacts?limit=5&q=${enc}`), get(`/inbox/conversations?q=${enc}`), lists.current])
      if (!live) return
      const top = <T,>(rows: T[] | undefined, keep: (r: T) => boolean = () => true) => (rows ?? []).filter(keep).slice(0, 5)
      setFound({ q, hits: [
        ...top<{ id: string; profile_name: string; phone: string | null }>(inbox?.conversations).map((c) => ({
          id: `c:${c.id}`, group: "Conversations", label: c.profile_name || c.phone || "Unknown", sub: c.phone ?? undefined,
          go: () => navigate({ to: "/dashboard/inbox", search: { c: c.id } }),
        })),
        ...top<{ id: string; name: string; phone: { country_code: string; number: string } }>(contacts?.contacts).map((c) => ({
          id: `p:${c.id}`, group: "Contacts", label: c.name, sub: `+${c.phone.country_code} ${c.phone.number}`,
          // Contacts search matches stored digits, and a saved number may hold spaces or dashes.
          go: () => navigate({ to: "/dashboard/contacts", search: { q: `${c.phone.country_code}${c.phone.number}`.replace(/\D/g, "") } }),
        })),
        ...top(templates?.templates, (t) => matches(t.name, q)).map((t) => ({
          id: `t:${t.id}`, group: "Templates", label: t.name, go: () => navigate({ to: "/dashboard/templates", search: { t: t.id } }),
        })),
        ...top(campaigns?.broadcasts, (b) => matches(`${b.name} ${b.template_name}`, q)).map((b) => ({
          id: `b:${b.id}`, group: "Campaigns", label: b.name, sub: b.template_name, go: () => navigate({ to: "/dashboard/broadcasts/$id", params: { id: b.id } }),
        })),
        ...top(flows ?? undefined, (f) => matches(f.name, q)).map((f) => ({
          id: `f:${f.id}`, group: "Automation", label: f.name, go: () => navigate({ to: "/dashboard/automation/$id", params: { id: f.id } }),
        })),
      ] })
    }, 300)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [q, navigate])

  // Results are kept with the query they answer, so stale ones never show for newer text.
  const pending = !!q && found.q !== q
  const records = pending ? [] : found.hits
  const hits: Hit[] = q
    ? [
        ...SHORTCUTS.filter((s) => matches(`${s.label} ${s.sub} ${s.words}`, q)).slice(0, 6).map((s) => ({
          id: `s:${s.label}`, group: "Pages & settings", label: s.label, sub: s.sub, go: () => navigate({ to: s.to, hash: s.hash }),
        })),
        ...records,
        // Always there, so Enter works before records arrive and the full filtered list stays one step away.
        { id: "all", group: "More", label: `All contacts matching “${q}”`, go: () => navigate({ to: "/dashboard/contacts", search: { q } }) },
      ]
    : []
  const active = Math.max(0, hits.findIndex((h) => h.id === activeId))

  function pick(hit: Hit | undefined) {
    if (!hit) return
    hit.go()
    setQuery("")
    setOpen(false)
    input.current?.blur()
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault()
      setOpen(true)
      if (hits.length) setActiveId(hits[(active + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length].id)
    } else if (e.key === "Escape") {
      setOpen(false)
      input.current?.blur()
    }
  }

  return (
    <form
      role="search"
      className="relative min-w-0 flex-1 md:flex-[0_1_230px]"
      onSubmit={(e) => {
        e.preventDefault()
        pick(hits[active])
      }}
    >
      <label className="flex min-h-8 items-center gap-[7px] rounded-full bg-[var(--op-field)] pr-[5px] pl-3 text-[13px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.07),inset_0_0_0_1px_rgba(20,20,20,0.03)] transition-[background,box-shadow] duration-200 focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12),0_4px_14px_rgba(124,45,18,0.08)] hover:bg-[var(--op-field-hover)]">
        <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
        <span className="sr-only">Search pages, settings, contacts, templates and campaigns</span>
        <input
          ref={input}
          type="search"
          role="combobox"
          aria-expanded={open && !!q}
          aria-controls="global-search-results"
          aria-activedescendant={open && hits[active] ? `global-search-${active}` : undefined}
          autoComplete="off"
          placeholder="Search everything"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setActiveId("")
            setOpen(true)
          }}
          onFocus={() => {
            lists.current = null
            setOpen(true)
          }}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          className="min-w-0 flex-1 border-0 bg-transparent text-[var(--op-ink)] outline-none"
        />
        <kbd className="hidden rounded-md bg-[var(--op-card)] px-1.5 py-0.5 font-sans text-[11px] font-semibold text-[var(--op-ink-3)] shadow-[0_1px_1.5px_rgba(20,20,20,0.14),0_0_0_0.5px_rgba(20,20,20,0.06)] sm:block">⌘K</kbd>
      </label>
      {open && q && (
        <div
          id="global-search-results"
          role="listbox"
          aria-label="Search results"
          // Keeps focus in the input so a click lands before the blur closes the list.
          onMouseDown={(e) => e.preventDefault()}
          className="absolute top-[calc(100%+8px)] right-0 left-0 z-40 max-h-[70vh] md:right-auto md:w-[420px] overflow-y-auto rounded-2xl bg-[var(--op-card)] p-1.5 shadow-[0_18px_40px_rgba(20,20,20,0.14),0_0_0_1px_rgba(20,20,20,0.05)]"
        >
          {hits.map((h, i) => (
            <div key={h.id}>
              {h.group !== hits[i - 1]?.group && <div className="px-2.5 pt-2 pb-1 text-[11px] font-semibold text-[var(--op-muted)]">{h.group}</div>}
              <div
                id={`global-search-${i}`}
                role="option"
                aria-selected={i === active}
                onMouseEnter={() => setActiveId(h.id)}
                onClick={() => pick(h)}
                className={`flex cursor-pointer items-center justify-between gap-3 rounded-xl px-2.5 py-2 text-[13px] ${i === active ? "bg-[var(--op-peach-2)]" : ""}`}
              >
                <span className="truncate font-medium text-[var(--op-ink)]">{h.label}</span>
                {h.sub && <span className="flex-none truncate text-xs text-[var(--op-muted)]">{h.sub}</span>}
              </div>
            </div>
          ))}
          {pending && <div className="px-2.5 py-2 text-[13px] text-[var(--op-muted)]">Searching…</div>}
        </div>
      )}
    </form>
  )
}

function TopBar() {
  const navigate = useNavigate()
  const { user } = useRouteContext({ from: "/dashboard" })
  const name = `${user.first_name ?? ""} ${user.last_name ?? ""}`.trim() || user.email
  const sub = user.org_name ?? ""
  const [unread, setUnread] = useState(false)

  // ponytail: checked once per page load; the Inbox itself has the live list.
  useEffect(() => {
    fetch(`${API}/inbox/conversations?unread=true`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setUnread(!!d?.conversations?.length))
      .catch(() => {})
  }, [])

  async function logout() {
    try {
      await fetch(`${API}/auth/logout`, { method: "POST", credentials: "include" })
    } finally {
      resetAnalytics()
      navigate({ to: "/login" })
    }
  }

  return (
    <div className="flex items-center justify-between gap-2.5 rounded-[20px] bg-[var(--op-panel)] py-2 pr-3 pl-2.5">
      <Link to="/dashboard" className="md:hidden" aria-label="Overview"><Logo size={30} /></Link>
      <GlobalSearch />
      <div className="flex items-center gap-2.5">
        <ThemeToggle />
        <Link
          to="/dashboard/inbox"
          aria-label={unread ? "Inbox, unread messages" : "Inbox"}
          className="relative flex size-9 items-center justify-center rounded-full bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.06),0_0_0_1px_rgba(20,20,20,0.05)]"
        >
          <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M6.5 5h11A2.5 2.5 0 0 1 20 7.5v9a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 16.5v-9A2.5 2.5 0 0 1 6.5 5zM4.5 7l7.5 5.5L19.5 7" /></svg>
          {unread && <span className="absolute top-[7px] right-2 size-2 rounded-full border-2 border-white bg-[#F2551B] box-content" />}
        </Link>
        <DropdownMenu>
          <DropdownMenuTrigger className="flex cursor-pointer items-center gap-2.5 rounded-full border-0 bg-transparent py-0.5 pr-1 pl-1.5 text-left">
            <Avatar name={name} size={34} />
            <span className="hidden flex-col leading-[1.3] sm:flex">
              <span className="text-sm font-semibold">{name}</span>
              {sub && <span className="text-xs text-[var(--op-muted)]">{sub}</span>}
            </span>
          </DropdownMenuTrigger>
          {/* Portalled outside .op-app, so it opts back into the dashboard font here. */}
          <DropdownMenuContent align="end" className="op-app min-w-60 rounded-2xl border-[var(--op-line)] p-1.5 shadow-[0_18px_40px_rgba(20,20,20,0.14)]">
            <DropdownMenuLabel className="flex items-center gap-3 px-2.5 py-2 font-normal">
              <Avatar name={name} size={36} />
              <span className="flex min-w-0 flex-col leading-tight">
                <span className="truncate text-[14px] font-semibold text-[var(--op-ink)]">{name}</span>
                <span className="truncate text-[12px] text-[var(--op-muted)]">{user.email}</span>
              </span>
            </DropdownMenuLabel>
            <DropdownMenuSeparator className="mx-1 my-1 bg-[var(--op-line-2)]" />
            <DropdownMenuItem onClick={() => navigate({ to: "/dashboard/settings" })} className="cursor-pointer gap-3 rounded-xl px-2.5 py-2 text-[14px] focus:bg-[var(--op-peach-2)]">
              <span className="flex size-8 flex-none items-center justify-center rounded-lg bg-[var(--op-peach)]">
                <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICON.settings} /></svg>
              </span>
              Settings
            </DropdownMenuItem>
            <DropdownMenuItem onClick={logout} className="cursor-pointer gap-3 rounded-xl px-2.5 py-2 text-[14px] text-[var(--op-bad)] focus:bg-[var(--op-bad-bg)] focus:text-[var(--op-bad)]">
              <span className="flex size-8 flex-none items-center justify-center rounded-lg bg-[var(--op-bad-bg)]">
                <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--op-bad)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4M10 16l-4-4 4-4M6 12h10" /></svg>
              </span>
              Log out
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  )
}

// Mobile: the sidebar is hidden, so the menu becomes a scrollable strip under the top bar.
function MobileNav() {
  const path = useRouterState({ select: (s) => s.location.pathname })
  return (
    <nav aria-label="Primary" className="flex gap-1 overflow-x-auto rounded-[20px] bg-[var(--op-panel)] p-1.5 md:hidden">
      {[...MENU, ...GENERAL].map((n) => {
        const on = n.to === "/dashboard" ? path === "/dashboard" || path === "/dashboard/" : path.startsWith(n.to!)
        return (
          <Link key={n.id} to={n.to} className={`flex flex-none items-center gap-2 rounded-xl px-3 py-2 text-sm no-underline ${on ? "bg-[var(--op-card)] font-semibold text-[var(--op-ink)]" : "text-[var(--op-muted)]"}`}>
            <Icon d={ICON[n.id]} active={on} />
            {n.label}
          </Link>
        )
      })}
    </nav>
  )
}

export function DashboardShell({ children }: { children: React.ReactNode }) {
  return (
    <div className="op-app flex min-h-dvh gap-3 bg-[var(--op-bg)] p-3 text-sm text-[var(--op-ink)]">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <TopBar />
        <MobileNav />
        {children}
      </div>
    </div>
  )
}
