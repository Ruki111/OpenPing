import { redirect } from "@tanstack/react-router"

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
  email_verified?: boolean
  phone_verified?: boolean
  pending_email?: string | null
  password_changed_at?: string | null
  email_change_needs_confirmation?: boolean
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
export async function requireUser({ location }: { location: { href: string } }) {
  const user = await fetchMe()
  if (!user) throw redirect({ to: "/login", search: { from: location.href } })
  return { user }
}

export async function redirectIfSignedIn() {
  if (await fetchMe()) throw redirect({ to: "/dashboard" })
}
