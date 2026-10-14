import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { requireUser } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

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

  // Someone who is already connected lands on the webhook step, not the intro.
  useEffect(() => {
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: Connection | null) => {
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
        // FastAPI validation errors arrive as a list of {msg, loc}.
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

  const stepIndex = STEPS.findIndex((s) => s.key === step);

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-xl">
        <CardHeader>
          <p className="text-xs text-muted-foreground">
            Step {stepIndex + 1} of {STEPS.length} · {STEPS[stepIndex].label}
          </p>
          <CardTitle>Connect your WhatsApp</CardTitle>
          <CardDescription>
            OpenPing sends through your own WhatsApp Business Account using the
            Cloud API.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {step === "intro" && (
            <div className="flex flex-col gap-4 text-sm">
              <p>Have these four things ready from the Meta developer dashboard:</p>
              <ol className="list-decimal space-y-2 pl-5">
                <li>
                  <b>Access token</b> — create a <i>System User</i> in Business
                  Manager and generate a permanent token with{" "}
                  <code>whatsapp_business_management</code> and{" "}
                  <code>whatsapp_business_messaging</code>. The temporary
                  24-hour token from the dashboard will stop working.
                </li>
                <li>
                  <b>WhatsApp Business Account ID</b> — WhatsApp → API Setup.
                </li>
                <li>
                  <b>Phone number ID</b> — the number you will send from, on the
                  same page.
                </li>
                <li>
                  <b>App secret</b> — App settings → Basic. OpenPing uses it to
                  verify that webhooks really come from Meta.
                </li>
              </ol>
              <Button
                onClick={() => setStep("credentials")}
                className="self-start"
              >
                I have them
              </Button>
            </div>
          )}

          {step === "credentials" && (
            <form onSubmit={connect} className="flex flex-col gap-4">
              {connection?.connected && (
                <p className="rounded-md bg-muted p-3 text-sm">
                  Currently connected:{" "}
                  {connection.display_phone_number ?? connection.phone_number_id}{" "}
                  (token {connection.token_hint}). Submitting replaces it.
                </p>
              )}
              <Field
                id="access_token"
                label="Access token"
                type="password"
                value={form.access_token}
                onChange={set("access_token")}
              />
              <Field
                id="waba_id"
                label="WhatsApp Business Account ID"
                value={form.waba_id}
                onChange={set("waba_id")}
              />
              <Field
                id="phone_number_id"
                label="Phone number ID"
                value={form.phone_number_id}
                onChange={set("phone_number_id")}
              />
              <Field
                id="app_secret"
                label="App secret"
                type="password"
                value={form.app_secret}
                onChange={set("app_secret")}
              />
              {error && <p className="text-sm text-destructive">{error}</p>}
              <div className="flex gap-2">
                <Button type="button" variant="outline" onClick={() => setStep("intro")}>
                  Back
                </Button>
                <Button type="submit" disabled={loading}>
                  {loading ? "Verifying with Meta…" : "Connect"}
                </Button>
              </div>
            </form>
          )}

          {step === "webhook" && connection?.connected && (
            <div className="flex flex-col gap-4 text-sm">
              <p>
                Connected
                {connection.display_phone_number
                  ? ` as ${connection.display_phone_number}`
                  : ""}
                {connection.verified_name ? ` (${connection.verified_name})` : ""}.
                One last step: tell Meta where to send delivery updates and
                template approvals.
              </p>
              <p>
                In the Meta App Dashboard go to WhatsApp → Configuration →
                Webhook, paste the values below, then subscribe to the{" "}
                <code>messages</code> and <code>message_template_*</code>{" "}
                fields.
              </p>
              <CopyField label="Callback URL" value={connection.webhook_url ?? ""} />
              <CopyField
                label="Verify token"
                value={connection.webhook_verify_token ?? ""}
              />
              <p className="text-muted-foreground">
                Meta needs to reach that URL over the public internet. When
                running locally, expose the API with a tunnel first.
              </p>
              <Button onClick={() => navigate({ to: "/dashboard" })} className="self-start">
                Go to dashboard
              </Button>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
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
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type={type}
        value={value}
        onChange={onChange}
        required
        autoComplete="off"
      />
    </div>
  );
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex flex-col gap-2">
      <Label>{label}</Label>
      <div className="flex gap-2">
        <Input readOnly value={value} />
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            navigator.clipboard.writeText(value).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
    </div>
  );
}
