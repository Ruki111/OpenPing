import { Outlet, createFileRoute } from "@tanstack/react-router"

import { DashboardShell } from "@/components/dashboard-shell"
import { OnboardingGate } from "@/components/onboarding-gate"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { requireUser } from "@/lib/auth"

export const Route = createFileRoute("/dashboard")({
  beforeLoad: requireUser,
  component: DashboardLayout,
})

function DashboardLayout() {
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
