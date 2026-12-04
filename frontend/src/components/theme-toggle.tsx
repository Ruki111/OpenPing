import { useEffect, useSyncExternalStore } from "react"
import { useTheme } from "next-themes"

const noop = () => () => {}

// Phones: matches the md breakpoint where the toggle is hidden, plus a touch screen so a narrow desktop window keeps its choice.
const PHONE = "(max-width: 767px) and (pointer: coarse)"

// Phones have no toggle, so they always follow the phone's own light/dark setting.
// This clears a choice that an older build saved on the phone.
export function PhoneSystemTheme() {
  const { theme, setTheme } = useTheme()
  useEffect(() => {
    if (theme && theme !== "system" && window.matchMedia(PHONE).matches) setTheme("system")
  }, [theme, setTheme])
  return null
}

// Sun / moon switch, shown from the md breakpoint up. The theme follows the OS until someone flips it; next-themes remembers the choice.
export function ThemeToggle({ className = "" }: { className?: string }) {
  const { resolvedTheme, setTheme } = useTheme()
  // The real theme is only known in the browser; render a neutral button on the server.
  const mounted = useSyncExternalStore(noop, () => true, () => false)
  const dark = mounted && resolvedTheme === "dark"
  return (
    <button
      type="button"
      onClick={() => setTheme(dark ? "light" : "dark")}
      aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
      title={dark ? "Light mode" : "Dark mode"}
      className={`hidden size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.06),0_0_0_1px_rgba(20,20,20,0.05)] md:flex ${className}`}
    >
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        {dark ? (
          <path d="M12 7.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9zM12 2.5v2M12 19.5v2M4.6 4.6 6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4" />
        ) : (
          <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />
        )}
      </svg>
    </button>
  )
}
