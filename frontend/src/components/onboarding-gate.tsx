import { useNavigate } from "@tanstack/react-router"
import { useEffect, useState } from "react"

import { API } from "@/lib/api"
import { Skeleton } from "@/components/op"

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

  if (ready) return <>{children}</>
  return (
    <div role="status" aria-label="Loading" className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <Skeleton className="h-9 w-48" />
      <Skeleton className="h-4 w-72" />
      <div className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5 pt-2">
        {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[140px] rounded-[22px]" />)}
      </div>
    </div>
  )
}
