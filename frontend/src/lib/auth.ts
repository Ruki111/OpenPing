import { redirect } from "@tanstack/react-router"

import { API } from "@/lib/api"

export type MeUser = {
  id: number
  email: string
  first_name?: string
  last_name?: string
  org_name?: string
  role_type?: string
}

// The session is an HTTP-only cookie the browser can't read, so ask the API
// who we are. Any failure (401, network) counts as signed out.
export async function fetchMe(): Promise<MeUser | null> {
  try {
    const res = await fetch(`${API}/auth/me`, { credentials: "include" })
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

// beforeLoad guard for the app: send signed-out users to login, remembering
// where they were headed. Returns the user as route context.
export async function requireUser({ location }: { location: { href: string } }) {
  const user = await fetchMe()
  if (!user) throw redirect({ to: "/login", search: { from: location.href } })
  return { user }
}

// beforeLoad guard for the auth pages: already signed in → into the app.
export async function redirectIfSignedIn() {
  if (await fetchMe()) throw redirect({ to: "/dashboard" })
}
