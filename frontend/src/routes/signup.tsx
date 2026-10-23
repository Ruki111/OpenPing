import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import { API } from "@/lib/api";
import { redirectIfSignedIn } from "@/lib/auth";
import { AuthLayout, authInput, authLabel, authLink, authPrimary } from "@/components/auth-layout";

export const Route = createFileRoute("/signup")({
  // Sign-in pages stay out of search results.
  head: () => ({ meta: [{ title: "Create account · OpenPing" }, { name: "robots", content: "noindex" }] }),
  beforeLoad: redirectIfSignedIn,
  component: SignupPage,
});

function SignupPage() {
  const navigate = useNavigate();
  const [form, setForm] = useState({
    first_name: "",
    last_name: "",
    email: "",
    password: "",
    org_name: "",
    phone_country_code: "",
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

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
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
            country_code: form.phone_country_code,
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
        setError(data.detail ?? "Signup failed");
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
    <AuthLayout title="Create your account" subtitle="Set up your OpenPing workspace." wide>
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="First name" autoComplete="given-name" value={form.first_name} onChange={set("first_name")} />
          <Field label="Last name" autoComplete="family-name" value={form.last_name} onChange={set("last_name")} />
        </div>
        <Field label="Email" type="email" autoComplete="email" value={form.email} onChange={set("email")} />
        <Field label="Password" type="password" autoComplete="new-password" value={form.password} onChange={set("password")} />
        <Field label="Organization name" autoComplete="organization" value={form.org_name} onChange={set("org_name")} />
        <div className="grid grid-cols-[7rem_1fr] gap-3">
          <Field label="Country code" inputMode="numeric" value={form.phone_country_code} onChange={set("phone_country_code")} />
          <Field label="Phone number" type="tel" autoComplete="tel-national" value={form.phone_number} onChange={set("phone_number")} />
        </div>
        <Field label="Address" autoComplete="address-line1" value={form.address_line_1} onChange={set("address_line_1")} />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Country" autoComplete="country-name" value={form.address_country} onChange={set("address_country")} />
          <Field label="Postal code" autoComplete="postal-code" value={form.address_postal_code} onChange={set("address_postal_code")} />
        </div>

        {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-sm text-[var(--op-bad)]">{error}</p>}
        <button type="submit" className={`${authPrimary} mt-2`} disabled={loading}>
          {loading ? "Creating account…" : "Create account"}
        </button>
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

function Field({ label, ...input }: { label: string } & React.ComponentProps<"input">) {
  return (
    // Align inputs across grid rows even when labels wrap.
    <label className={`${authLabel} h-full`}>
      <span className="leading-tight">{label}</span>
      <input required className={`${authInput} mt-auto`} {...input} />
    </label>
  );
}
