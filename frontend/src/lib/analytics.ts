import type { CaptureResult, PostHog } from "posthog-js"

const DEFAULT_HOST = "https://us.i.posthog.com"

// Dashboard URLs can hold phone numbers (?q=) and record IDs, so no event keeps a query or hash.
export function stripUrlParams<T>(value: T): T {
  if (typeof value === "string") return (/^https?:\/\//i.test(value) ? value.replace(/[?#].*$/s, "") : value) as T
  if (Array.isArray(value)) return value.map(stripUrlParams) as T
  if (value && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([key, v]) => [key, stripUrlParams(v)])) as T
  }
  return value
}

export function scrubEvent(event: CaptureResult | null): CaptureResult | null {
  return event && {
    ...event,
    properties: stripUrlParams(event.properties),
    $set: stripUrlParams(event.$set),
    $set_once: stripUrlParams(event.$set_once),
  }
}

let client: Promise<PostHog | null> | undefined

// Loaded on demand, so builds without a token never download the SDK.
function load(): Promise<PostHog | null> {
  const token = import.meta.env.VITE_POSTHOG_PROJECT_TOKEN
  if (!token || typeof window === "undefined") return Promise.resolve(null)
  client ??= import("posthog-js")
    .then(({ default: posthog }) =>
      posthog.init(token, {
        api_host: import.meta.env.VITE_POSTHOG_HOST || DEFAULT_HOST,
        defaults: "2026-08-30",
        before_send: scrubEvent,
        // Clicks carry the clicked text, which in the workspace is contact names and messages.
        autocapture: { url_ignorelist: [/^[^?#]*\/(dashboard|onboarding)(\/|$|\?|#)/] },
        // Flag requests send the landing URL without going through before_send.
        advanced_disable_feature_flags: true,
        // Set here so the PostHog project settings can't turn them on and record customer data.
        disable_session_recording: true,
        capture_heatmaps: false,
        capture_dead_clicks: false,
        capture_exceptions: false,
        capture_performance: false,
      }),
    )
    // Ad blockers can block the SDK; the app must work without it.
    .catch(() => null)
  return client
}

export function startAnalytics() {
  void load()
}

// Only the opaque user ID is sent: no name, email or phone.
export function identifyUser(id: string) {
  void load().then((posthog) => posthog?.identify(id))
}

export function resetAnalytics() {
  void load().then((posthog) => posthog?.reset())
}
