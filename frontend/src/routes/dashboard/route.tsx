import { Outlet, createFileRoute } from "@tanstack/react-router"
import { useEffect } from "react"
import { toast } from "sonner"

import { DashboardShell } from "@/components/dashboard-shell"
import { OnboardingGate } from "@/components/onboarding-gate"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { API } from "@/lib/api"
import { requireUser } from "@/lib/auth"
import { connectInboxLive, TEMPLATES_CHANGED } from "@/lib/inbox-live"

export const Route = createFileRoute("/dashboard")({
  beforeLoad: requireUser,
  component: DashboardLayout,
})

function DashboardLayout() {
  // Meta's review result arrives by webhook; surface it wherever the user is.
  useEffect(() => connectInboxLive(API, (change) => {
    window.dispatchEvent(new Event(TEMPLATES_CHANGED))
    if (change?.field !== "message_template_status_update") return
    const text = `Template "${change.template}" is ${change.status.toLowerCase().replaceAll("_", " ")}`
    if (change.status === "APPROVED") toast.success(text)
    else if (change.status === "REJECTED" || change.status === "DISABLED") toast.error(text)
    else toast.info(text)
  }, () => {}, "templates"), [])

  return (
    <TooltipProvider>
      <DashboardShell>
        <main className="flex min-w-0 flex-1 flex-col rounded-3xl bg-[var(--op-panel)]">
          <OnboardingGate>
            <Outlet />
          </OnboardingGate>
        </main>
      </DashboardShell>
      <Toaster />
    </TooltipProvider>
  )
}
