import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import { API } from "@/lib/api";
import { redirectIfSignedIn } from "@/lib/auth";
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

export const Route = createFileRoute("/signup")({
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

      // In production the account must confirm its email first: no session
      // exists until the magic link is opened.
      const signup = await signupRes.json().catch(() => ({}));
      if (signup.verification_required) {
        setVerifyEmail(true);
        return;
      }

      // admin-signup doesn't set a cookie — log in to establish the session.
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
      <div className="flex min-h-screen items-center justify-center p-4">
        <Card className="w-full max-w-md">
          <CardHeader>
            <CardTitle>Check your email</CardTitle>
            <CardDescription>
              We sent a verification link to {form.email}. Open it to finish
              creating your account. The link expires in one hour.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Link to="/login" className="text-sm text-primary underline">
              Back to sign in
            </Link>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle>Create your account</CardTitle>
          <CardDescription>Set up your OpenPing workspace.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onSubmit} className="flex flex-col gap-4">
            <div className="grid grid-cols-2 gap-3">
              <Field id="first_name" label="First name" value={form.first_name} onChange={set("first_name")} />
              <Field id="last_name" label="Last name" value={form.last_name} onChange={set("last_name")} />
            </div>
            <Field id="email" label="Email" type="email" value={form.email} onChange={set("email")} />
            <Field id="password" label="Password" type="password" value={form.password} onChange={set("password")} />
            <Field id="org_name" label="Organization name" value={form.org_name} onChange={set("org_name")} />
            <div className="grid grid-cols-[8rem_1fr] gap-3">
              <Field id="phone_country_code" label="Country code" value={form.phone_country_code} onChange={set("phone_country_code")} />
              <Field id="phone_number" label="Phone number" value={form.phone_number} onChange={set("phone_number")} />
            </div>
            <Field id="address_line_1" label="Address" value={form.address_line_1} onChange={set("address_line_1")} />
            <div className="grid grid-cols-2 gap-3">
              <Field id="address_country" label="Country" value={form.address_country} onChange={set("address_country")} />
              <Field id="address_postal_code" label="Postal code" value={form.address_postal_code} onChange={set("address_postal_code")} />
            </div>

            {error && <p className="text-sm text-destructive">{error}</p>}
            <Button type="submit" disabled={loading}>
              {loading ? "Creating account…" : "Create account"}
            </Button>
            <p className="text-center text-sm text-muted-foreground">
              Already have an account?{" "}
              <Link to="/login" className="text-primary underline">
                Sign in
              </Link>
            </p>
          </form>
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
    // h-full + mt-auto keep the inputs on one line in a grid row even if a
    // label wraps to two lines.
    <div className="flex h-full flex-col gap-2">
      <Label htmlFor={id} className="leading-tight">
        {label}
      </Label>
      <Input id={id} type={type} value={value} onChange={onChange} required className="mt-auto" />
    </div>
  );
}
