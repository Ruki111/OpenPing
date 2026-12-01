// Meta's WhatsApp Embedded Signup (v4). The pop-up reports the chosen WABA and number by
// postMessage, and FB.login's callback returns a code the API trades for the business token.

export type EmbeddedSignupConfig = { app_id: string; config_id: string; graph_version: string }
export type SignupResult = { code: string; waba_id: string; phone_number_id: string }

type FacebookSdk = {
  init(options: Record<string, unknown>): void
  login(callback: (response: { authResponse?: { code?: string } | null }) => void, options: Record<string, unknown>): void
}

type SignupEvent =
  | { kind: "finish"; waba_id: string; phone_number_id: string }
  | { kind: "cancel"; step: string }
  | { kind: "error"; message: string }

// Exact host check: Meta's own sample uses endsWith("facebook.com"), which also accepts
// a page on evilfacebook.com.
export function isFacebookOrigin(origin: string): boolean {
  try {
    const url = new URL(origin)
    return url.protocol === "https:" && (url.hostname === "facebook.com" || url.hostname.endsWith(".facebook.com"))
  } catch {
    return false
  }
}

const ID = /^[0-9]+$/

/** One postMessage from the pop-up, or null when it is not an Embedded Signup message. */
export function parseSignupMessage(origin: string, data: unknown): SignupEvent | null {
  if (!isFacebookOrigin(origin) || typeof data !== "string") return null
  let message: { type?: unknown; event?: unknown; data?: Record<string, unknown> }
  try {
    message = JSON.parse(data)
  } catch {
    return null
  }
  if (!message || message.type !== "WA_EMBEDDED_SIGNUP") return null
  const fields = message.data ?? {}
  if (message.event === "FINISH") {
    const waba_id = String(fields.waba_id ?? "")
    const phone_number_id = String(fields.phone_number_id ?? "")
    if (!ID.test(waba_id) || !ID.test(phone_number_id)) {
      return { kind: "error", message: "Meta did not return a WhatsApp Business Account and phone number." }
    }
    return { kind: "finish", waba_id, phone_number_id }
  }
  if (message.event === "CANCEL") return { kind: "cancel", step: String(fields.current_step ?? "") }
  if (message.event === "ERROR") return { kind: "error", message: String(fields.error_message ?? "Meta reported an error.") }
  // FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING and anything newer: OpenPing does not support them.
  return { kind: "error", message: "OpenPing supports WhatsApp Cloud API numbers only, not the WhatsApp Business app." }
}

let sdk: Promise<FacebookSdk> | null = null

/** Load and init Meta's SDK once. Call it before the click: FB.login must run inside the click
 *  handler, or the browser blocks the pop-up. */
export function loadFacebookSdk(config: EmbeddedSignupConfig): Promise<FacebookSdk> {
  sdk ??= new Promise<FacebookSdk>((resolve, reject) => {
    const w = window as unknown as { FB?: FacebookSdk; fbAsyncInit?: () => void }
    w.fbAsyncInit = () => {
      w.FB!.init({ appId: config.app_id, autoLogAppEvents: true, xfbml: false, version: config.graph_version })
      resolve(w.FB!)
    }
    const script = document.createElement("script")
    script.src = "https://connect.facebook.net/en_US/sdk.js"
    script.async = true
    script.crossOrigin = "anonymous"
    script.onerror = () => {
      sdk = null
      reject(new Error("Could not load Facebook. Check that no blocker stops connect.facebook.net."))
    }
    document.body.appendChild(script)
  })
  return sdk
}

/** Open the pop-up. Resolves once both the code and the chosen IDs have arrived, in either order. */
export function startEmbeddedSignup(fb: FacebookSdk, config: EmbeddedSignupConfig, target: Window = window): Promise<SignupResult> {
  return new Promise((resolve, reject) => {
    let code: string | null = null
    let ids: { waba_id: string; phone_number_id: string } | null = null
    let loginDone = false
    let finished = false
    const done = (error?: Error) => {
      if (finished) return
      finished = true
      target.removeEventListener("message", onMessage)
      if (error) reject(error)
      else resolve({ code: code!, ...ids! })
    }
    const settle = () => {
      if (code && ids) done()
      // Closing the pop-up early gives no code; the IDs may still come, but are useless alone.
      else if (loginDone && !code) done(new Error("Signup was not finished. Open it again to continue."))
    }
    const onMessage = (event: MessageEvent) => {
      const message = parseSignupMessage(event.origin, event.data)
      if (!message) return
      if (message.kind === "finish") {
        ids = { waba_id: message.waba_id, phone_number_id: message.phone_number_id }
        settle()
      } else if (message.kind === "cancel") {
        done(new Error("Signup was closed before it finished."))
      } else {
        done(new Error(message.message))
      }
    }
    target.addEventListener("message", onMessage)
    fb.login(
      (response) => {
        loginDone = true
        code = response.authResponse?.code ?? null
        // The FINISH message can trail the callback by a moment; wait briefly for it.
        if (code && !ids) setTimeout(() => done(new Error("Meta did not report which account was chosen. Try again.")), 3000)
        settle()
      },
      { config_id: config.config_id, response_type: "code", override_default_response_type: true, extras: { setup: {} } },
    )
  })
}
