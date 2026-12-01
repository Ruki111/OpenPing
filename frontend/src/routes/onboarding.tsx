import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { loadFacebookSdk, startEmbeddedSignup, type EmbeddedSignupConfig } from "@/lib/embedded-signup";
import { requireUser } from "@/lib/auth";
import { AuthLayout, authInput, authLabel, authPrimary, authSecondary } from "@/components/auth-layout";

export const Route = createFileRoute("/onboarding")({
  beforeLoad: requireUser,
  component: OnboardingPage,
});

type Connection = {
  connected: boolean;
  waba_id?: string;
  phone_number_id?: string;
  display_phone_number?: string | null;
  verified_name?: string | null;
  token_hint?: string;
  webhook_url?: string;
  webhook_verify_token?: string;
  // Present only when IS_WHATSAPP_EMBEDDED_SIGNUP_TURNED_ON and its Meta app settings are set.
  embedded_signup?: EmbeddedSignupConfig | null;
};

type Step = "intro" | "credentials" | "webhook";

const STEPS: { key: Step; label: string }[] = [
  { key: "intro", label: "Before you start" },
  { key: "credentials", label: "Connect" },
  { key: "webhook", label: "Webhook" },
];

function OnboardingPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<Step>("intro");
  const [connection, setConnection] = useState<Connection | null>(null);
  const [form, setForm] = useState({
    access_token: "",
    waba_id: "",
    phone_number_id: "",
    app_secret: "",
  });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [signup, setSignup] = useState<EmbeddedSignupConfig | null>(null);
  const [pin, setPin] = useState("");
  // FB.login must run inside the click, so the SDK is loaded before it.
  const fb = useRef<Awaited<ReturnType<typeof loadFacebookSdk>> | null>(null);
  const [fbReady, setFbReady] = useState(false);

  useEffect(() => {
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: Connection | null) => {
        if (data?.embedded_signup) {
          const config = data.embedded_signup;
          setSignup(config);
          loadFacebookSdk(config)
            .then((sdk) => {
              fb.current = sdk;
              setFbReady(true);
            })
            .catch((err: Error) => setError(err.message));
        }
        if (data?.connected) {
          setConnection(data);
          setForm((f) => ({
            ...f,
            waba_id: data.waba_id ?? "",
            phone_number_id: data.phone_number_id ?? "",
          }));
        }
      })
      .catch(() => {});
  }, []);

  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((prev) => ({ ...prev, [key]: e.target.value }));

  async function connect(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await fetch(`${API}/whatsapp/connection`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify(form),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(
          typeof data.detail === "string"
            ? data.detail
            : Array.isArray(data.detail)
              ? data.detail.map((d: { msg: string }) => d.msg).join(", ")
              : "Could not connect WhatsApp",
        );
        return;
      }
      setConnection(data);
      setForm((f) => ({ ...f, access_token: "", app_secret: "" }));
      setStep("webhook");
    } catch {
      setError("Could not reach the server");
    } finally {
      setLoading(false);
    }
  }

  async function connectWithFacebook(e: React.FormEvent) {
    e.preventDefault();
    if (!signup || !fb.current) return;
    setError("");
    setLoading(true);
    try {
      const result = await startEmbeddedSignup(fb.current, signup);
      const res = await fetch(`${API}/whatsapp/embedded-signup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ ...result, pin }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(formatError(data.detail, "Could not connect WhatsApp"));
        return;
      }
      setConnection(data);
      setPin("");
      setStep("webhook");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach the server");
    } finally {
      setLoading(false);
    }
  }

  const stepIndex = STEPS.findIndex((s) => s.key === step);
  const code = "rounded-md bg-[var(--op-chip)] px-1.5 py-0.5 font-mono text-[12px]";

  return (
    <AuthLayout
      wide
      eyebrow={`Step ${stepIndex + 1} of ${STEPS.length} · ${STEPS[stepIndex].label}`}
      title="Connect your WhatsApp"
      subtitle="OpenPing sends through your own WhatsApp Business Account using the Cloud API."
    >
      <ol aria-label="Progress" className="m-0 mb-6 flex list-none gap-2 p-0">
        {STEPS.map((s, i) => (
          <li key={s.key} className={`h-1.5 flex-1 rounded-full ${i <= stepIndex ? "bg-[#C2410C]" : "bg-[var(--op-line)]"}`}>
            <span className="sr-only">{s.label}{i === stepIndex ? " (current)" : ""}</span>
          </li>
        ))}
      </ol>

      {step === "intro" && signup && (
        <form onSubmit={connectWithFacebook} className="mb-6 flex flex-col gap-3 border-b border-[var(--op-line)] pb-6 text-sm leading-relaxed text-[var(--op-ink-2)]">
          <p className="m-0">
            <b className="text-[var(--op-ink)]">Connect with Facebook.</b> Meta's window lets you pick or create your business, WhatsApp Business
            Account and phone number. Nothing to copy.
          </p>
          {connection?.connected && (
            <p className="m-0 rounded-xl bg-[var(--op-peach-2)] p-3 text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]">
              Currently connected: {connection.display_phone_number ?? connection.phone_number_id}. Connecting again replaces it.
            </p>
          )}
          <label htmlFor="pin" className={authLabel}>
            Two-step verification PIN (6 digits)
            <input
              id="pin"
              type="password"
              inputMode="numeric"
              autoComplete="off"
              pattern="[0-9]{6}"
              maxLength={6}
              required
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/[^0-9]/g, ""))}
              aria-describedby="pin-help"
              className={authInput}
            />
          </label>
          <p id="pin-help" className="m-0 text-[var(--op-muted)]">
            A new number gets this PIN. If the number already has a PIN, enter that one. After you connect, add a payment method in WhatsApp
            Manager before you send.
          </p>
          {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-[var(--op-bad)]">{error}</p>}
          <button type="submit" disabled={loading || !fbReady} className={`${authPrimary} sm:w-auto sm:self-start`}>
            {!fbReady ? "Loading Facebook…" : loading ? "Connecting…" : "Connect with Facebook"}
          </button>
        </form>
      )}

      {step === "intro" && (
        <div className="flex flex-col gap-4 text-sm leading-relaxed text-[var(--op-ink-2)]">
          <p className="m-0">{signup ? "Or connect by hand. " : ""}Have these four things ready from the Meta developer dashboard:</p>
          <ol className="m-0 flex flex-col gap-3 pl-5">
            <li>
              <b className="text-[var(--op-ink)]">Access token</b>: create a <i>System User</i> in Business Manager and generate a permanent token with{" "}
              <code className={code}>whatsapp_business_management</code> and <code className={code}>whatsapp_business_messaging</code>. The temporary
              24-hour token from the dashboard will stop working.
            </li>
            <li>
              <b className="text-[var(--op-ink)]">WhatsApp Business Account ID</b>: WhatsApp → API Setup.
            </li>
            <li>
              <b className="text-[var(--op-ink)]">Phone number ID</b>: the number you will send from, on the same page.
            </li>
            <li>
              <b className="text-[var(--op-ink)]">App secret</b>: App settings → Basic. OpenPing uses it to verify that webhooks really come from Meta.
            </li>
          </ol>
          <button type="button" onClick={() => setStep("credentials")} className={`${authPrimary} mt-2 sm:w-auto sm:self-start`}>
            I have them
          </button>
        </div>
      )}

      {step === "credentials" && (
        <form onSubmit={connect} className="flex flex-col gap-4">
          {connection?.connected && (
            <p className="m-0 rounded-xl bg-[var(--op-peach-2)] p-3 text-sm text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]">
              Currently connected: {connection.display_phone_number ?? connection.phone_number_id} (token {connection.token_hint}). Submitting replaces it.
            </p>
          )}
          <Field id="access_token" label="Access token" type="password" value={form.access_token} onChange={set("access_token")} />
          <Field id="waba_id" label="WhatsApp Business Account ID" value={form.waba_id} onChange={set("waba_id")} />
          <Field id="phone_number_id" label="Phone number ID" value={form.phone_number_id} onChange={set("phone_number_id")} />
          <Field id="app_secret" label="App secret" type="password" value={form.app_secret} onChange={set("app_secret")} />
          {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-sm text-[var(--op-bad)]">{error}</p>}
          <div className="mt-2 flex gap-2">
            <button type="button" onClick={() => setStep("intro")} className={`${authSecondary} w-auto! flex-none`}>
              Back
            </button>
            <button type="submit" disabled={loading} className={`${authPrimary} flex-1`}>
              {loading ? "Verifying with Meta…" : "Connect"}
            </button>
          </div>
        </form>
      )}

      {step === "webhook" && connection?.connected && (
        <div className="flex flex-col gap-4 text-sm leading-relaxed text-[var(--op-ink-2)]">
          <p className="m-0">
            Connected
            {connection.display_phone_number ? ` as ${connection.display_phone_number}` : ""}
            {connection.verified_name ? ` (${connection.verified_name})` : ""}. One last step: tell Meta where to send delivery updates and
            template approvals.
          </p>
          <p className="m-0">
            In the Meta App Dashboard go to WhatsApp → Configuration → Webhook, paste the values below, then subscribe to the{" "}
            <code className={code}>messages</code> and <code className={code}>message_template_*</code> fields.
          </p>
          <CopyField label="Callback URL" value={connection.webhook_url ?? ""} />
          <CopyField label="Verify token" value={connection.webhook_verify_token ?? ""} />
          <p className="m-0 text-[var(--op-muted)]">
            Meta needs to reach that URL over the public internet. When running locally, expose the API with a tunnel first.
          </p>
          <button type="button" onClick={() => navigate({ to: "/dashboard" })} className={`${authPrimary} mt-2 sm:w-auto sm:self-start`}>
            Go to dashboard
          </button>
        </div>
      )}
    </AuthLayout>
  );
}

function Field({
  id,
  label,
  value,
  onChange,
  type = "text",
}: {
  id: string;
  label: string;
  value: string;
  onChange: (e: React.ChangeEvent<HTMLInputElement>) => void;
  type?: string;
}) {
  return (
    <label htmlFor={id} className={authLabel}>
      {label}
      <input id={id} type={type} value={value} onChange={onChange} required autoComplete="off" className={authInput} />
    </label>
  );
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <label className={authLabel}>
      {label}
      <span className="flex gap-2">
        <input readOnly value={value} className={`${authInput} font-mono text-[13px]`} />
        <button
          type="button"
          className={`${authSecondary} min-h-11 w-auto! flex-none`}
          onClick={() => {
            navigator.clipboard.writeText(value).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </span>
    </label>
  );
}
