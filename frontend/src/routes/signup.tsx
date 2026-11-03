import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { EyeIcon, EyeOffIcon } from "lucide-react";
import { useState } from "react";

import { API } from "@/lib/api";
import { redirectIfSignedIn } from "@/lib/auth";
import { COUNTRIES, type Country } from "@/lib/countries";
import { CountryPicker } from "@/components/country-picker";
import { AuthLayout, authInput, authLabel, authLink, authPrimary, authSecondary } from "@/components/auth-layout";

export const Route = createFileRoute("/signup")({
  // Sign-in pages stay out of search results.
  head: () => ({ meta: [{ title: "Create account · OpenPing" }, { name: "robots", content: "noindex" }] }),
  beforeLoad: redirectIfSignedIn,
  component: SignupPage,
});

function SignupPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<1 | 2>(1);
  const [showPassword, setShowPassword] = useState(false);
  const [form, setForm] = useState({
    first_name: "",
    last_name: "",
    email: "",
    password: "",
    org_name: "",
    phone_country: "",
    phone_number: "",
    address_country: "",
    address_postal_code: "",
    address_line_1: "",
  });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [verifyEmail, setVerifyEmail] = useState(false);

  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((prev) => ({ ...prev, [key]: e.target.value }));
  const phoneCountry = COUNTRIES.find((c) => c.iso === form.phone_country);

  // Each picker prefills the other, but never over one the user chose themselves:
  // a phone from one country and an address in another is normal.
  const [picked, setPicked] = useState({ phone: false, address: false });

  function pickPhoneCountry(c: Country) {
    setPicked((p) => ({ ...p, phone: true }));
    setForm((prev) => ({ ...prev, phone_country: c.iso, address_country: picked.address ? prev.address_country : c.name }));
  }

  function pickAddressCountry(c: Country) {
    setPicked((p) => ({ ...p, address: true }));
    setForm((prev) => ({ ...prev, address_country: c.name, phone_country: picked.phone ? prev.phone_country : c.iso }));
  }

  function goBack() {
    setError("");
    setStep(1);
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");

    if (step === 1) {
      setStep(2);
      return;
    }

    if (!form.phone_country || !form.address_country) {
      setError("Choose your phone country and address country.");
      return;
    }
    setLoading(true);
    try {
      const signupRes = await fetch(`${API}/auth/admin-signup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          first_name: form.first_name,
          last_name: form.last_name,
          email: form.email,
          password: form.password,
          org_name: form.org_name,
          phone: {
            country_code: phoneCountry?.dial ?? "",
            number: form.phone_number,
          },
          address: {
            country: form.address_country,
            postal_code: form.address_postal_code,
            address_line_1: form.address_line_1,
          },
        }),
      });
      if (!signupRes.ok) {
        const data = await signupRes.json().catch(() => ({}));
        setError(data.detail ?? "Could not create your account. Try again.");
        return;
      }

      // Production signup creates no session until the email magic link is opened.
      const signup = await signupRes.json().catch(() => ({}));
      if (signup.verification_required) {
        setVerifyEmail(true);
        return;
      }

      // Signup sets no cookie; log in to establish the session.
      const loginRes = await fetch(`${API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email: form.email, password: form.password }),
      });
      if (!loginRes.ok) {
        navigate({ to: "/login" });
        return;
      }
      navigate({ to: "/dashboard" });
    } catch {
      setError("Could not reach the server");
    } finally {
      setLoading(false);
    }
  }

  if (verifyEmail) {
    return (
      <AuthLayout
        title="Check your email"
        subtitle={<>We sent a verification link to <b className="font-semibold text-[var(--op-ink)]">{form.email}</b>. Open it to finish creating your account. The link expires in one hour.</>}
      >
        <Link to="/login" className={authLink}>
          Back to sign in
        </Link>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title={step === 1 ? "Create your account" : "How we reach you"}
      subtitle={
        step === 1
          ? "A couple of short steps — then you’re in."
          : "Used to set up your WhatsApp workspace and contact you if needed."
      }
      wide
    >
      <StepProgress step={step} />
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        {step === 1 ? (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="First name" autoComplete="given-name" value={form.first_name} onChange={set("first_name")} />
              <Field label="Last name" autoComplete="family-name" value={form.last_name} onChange={set("last_name")} />
            </div>
            <Field label="Email" type="email" autoComplete="email" value={form.email} onChange={set("email")} />
            <PasswordField
              value={form.password}
              onChange={set("password")}
              show={showPassword}
              onToggle={() => setShowPassword((v) => !v)}
            />
            <Field label="Business name" autoComplete="organization" value={form.org_name} onChange={set("org_name")} />
          </>
        ) : (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-[7.5rem_1fr]">
              <CountryPicker
                label="Country / code"
                selected={phoneCountry}
                onPick={pickPhoneCountry}
                show={(c) => <><span className="tabular-nums">+{c.dial}</span> <span className="text-[var(--op-muted)]">{c.iso}</span></>}
              />
              <Field label="Phone number" type="tel" autoComplete="tel-national" value={form.phone_number} onChange={set("phone_number")} />
            </div>
            <Field label="Street address" autoComplete="address-line1" value={form.address_line_1} onChange={set("address_line_1")} />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <CountryPicker
                label="Country"
                selected={COUNTRIES.find((c) => c.name === form.address_country)}
                onPick={pickAddressCountry}
                show={(c) => c.name}
                hideDial
              />
              <Field label="ZIP / postal code" autoComplete="postal-code" value={form.address_postal_code} onChange={set("address_postal_code")} />
            </div>
          </>
        )}

        {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-sm text-[var(--op-bad)]">{error}</p>}

        {step === 1 ? (
          <button type="submit" className={`${authPrimary} mt-2`}>
            Continue
          </button>
        ) : (
          <div className="mt-2 flex flex-col gap-2.5 sm:flex-row-reverse">
            <button type="submit" className={authPrimary} disabled={loading}>
              {loading ? "Creating account…" : "Create account"}
            </button>
            <button type="button" className={authSecondary} onClick={goBack} disabled={loading}>
              Back
            </button>
          </div>
        )}

        <p className="m-0 mt-2 text-center text-sm text-[var(--op-muted)]">
          Already have an account?{" "}
          <Link to="/login" className={authLink}>
            Sign in
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}

function StepProgress({ step }: { step: 1 | 2 }) {
  return (
    <div className="mb-6">
      <div className="flex items-center justify-between gap-3 text-xs font-medium text-[var(--op-muted)]">
        <span>Step {step} of 2</span>
        <span>{step === 1 ? "Your account" : "Contact details"}</span>
      </div>
      <div className="mt-2 h-1 overflow-hidden rounded-full bg-[var(--op-line-3)]" aria-hidden="true">
        <div
          className="h-full rounded-full bg-[#C2410C] transition-[width] duration-200 ease-out"
          style={{ width: step === 1 ? "50%" : "100%" }}
        />
      </div>
    </div>
  );
}

function Field({ label, ...input }: { label: string } & React.ComponentProps<"input">) {
  return (
    // Align inputs across grid rows even when labels wrap.
    <label className={`${authLabel} h-full`}>
      <span className="leading-tight">{label}</span>
      <input required className={`${authInput} mt-auto`} {...input} />
    </label>
  );
}

function PasswordField({
  value,
  onChange,
  show,
  onToggle,
}: {
  value: string;
  onChange: (e: React.ChangeEvent<HTMLInputElement>) => void;
  show: boolean;
  onToggle: () => void;
}) {
  const id = "signup-password";
  return (
    <div className={authLabel}>
      <label htmlFor={id} className="leading-tight">Password</label>
      <div className="relative mt-auto">
        <input
          id={id}
          required
          type={show ? "text" : "password"}
          autoComplete="new-password"
          value={value}
          onChange={onChange}
          className={`${authInput} pr-11`}
        />
        <button
          type="button"
          onClick={onToggle}
          className="absolute top-1/2 right-2.5 flex size-8 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent text-[var(--op-muted)] hover:text-[var(--op-ink)]"
          aria-label={show ? "Hide password" : "Show password"}
        >
          {show ? <EyeOffIcon className="size-4" /> : <EyeIcon className="size-4" />}
        </button>
      </div>
    </div>
  );
}
