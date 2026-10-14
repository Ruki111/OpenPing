import { Outlet, createFileRoute } from "@tanstack/react-router"

import { OnboardingGate } from "@/components/onboarding-gate"
import { AppSidebar } from "@/components/app-sidebar"
import { SiteHeader } from "@/components/site-header"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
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
      <SidebarProvider
        style={
          {
            "--sidebar-width": "calc(var(--spacing) * 72)",
            "--header-height": "calc(var(--spacing) * 12)",
          } as React.CSSProperties
        }
      >
        <AppSidebar variant="inset" />
        <SidebarInset>
          <SiteHeader />
          <OnboardingGate>
            <Outlet />
          </OnboardingGate>
        </SidebarInset>
        <Toaster />
      </SidebarProvider>
    </TooltipProvider>
  )
}
