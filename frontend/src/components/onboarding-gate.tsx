"use client"

import { useRouter } from "next/navigation"
import { useEffect, useState } from "react"

import { API } from "@/lib/api"

// Sends a signed-in user who has not connected WhatsApp to onboarding.
// Renders nothing until the answer is in, so the dashboard never flashes.
export function OnboardingGate({ children }: { children: React.ReactNode }) {
  const router = useRouter()
  const [ready, setReady] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (cancelled) return
        if (data && data.connected === false) {
          router.replace("/onboarding")
          return
        }
        setReady(true)
      })
      // Fail open: a status check that errors should not lock the app.
      .catch(() => !cancelled && setReady(true))
    return () => {
      cancelled = true
    }
  }, [router])

  return ready ? <>{children}</> : null
}
