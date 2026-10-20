import { useNavigate } from "@tanstack/react-router"
import { useEffect, useState } from "react"

import { API } from "@/lib/api"

// Redirect unconnected users to onboarding; wait for status to avoid flashing the dashboard.
export function OnboardingGate({ children }: { children: React.ReactNode }) {
  const navigate = useNavigate()
  const [ready, setReady] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (cancelled) return
        if (data && data.connected === false) {
          navigate({ to: "/onboarding", replace: true })
          return
        }
        setReady(true)
      })
      // Fail open: a status check that errors should not lock the app.
      .catch(() => !cancelled && setReady(true))
    return () => {
      cancelled = true
    }
  }, [navigate])

  return ready ? <>{children}</> : null
}
