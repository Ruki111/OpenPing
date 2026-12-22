import { redirect } from "@tanstack/react-router"

import { identifyUser } from "@/lib/analytics"
import { API } from "@/lib/api"

export type MeUser = {
  id: string
  email: string
  first_name?: string
  last_name?: string
  org_name?: string
  org_website?: string | null
  address?: { address_line_1?: string; city?: string; state?: string; postal_code?: string; country?: string }
  timezone?: string | null
  phone?: { country_code: string; number: string }
  password_changed_at?: string | null
  created_at?: string
}

// Resolve the HTTP-only session through the API; failures count as signed out.
export async function fetchMe(): Promise<MeUser | null> {
  try {
    const res = await fetch(`${API}/auth/me`, { credentials: "include" })
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

// Require login, preserving the destination; expose the user as route context.
// Hovering a link preloads its page, which only needs the code: the router drops a preload's
// context and runs this again on the click, so a preload asks the API nothing.
export async function requireUser({ location, preload }: { location: { href: string }; preload: boolean }) {
  if (preload) return {} as { user: MeUser }
  const user = await fetchMe()
  if (!user) throw redirect({ to: "/login", search: { from: location.href } })
  identifyUser(user.id)
  return { user }
}

export async function redirectIfSignedIn() {
  if (await fetchMe()) throw redirect({ to: "/dashboard" })
}
