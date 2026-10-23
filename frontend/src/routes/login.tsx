import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import { API } from "@/lib/api";
import { redirectIfSignedIn } from "@/lib/auth";
import { AuthLayout, authInput, authLabel, authLink, authPrimary, authSecondary } from "@/components/auth-layout";

export const Route = createFileRoute("/login")({
  // Sign-in pages stay out of search results.
  head: () => ({ meta: [{ title: "Sign in · OpenPing" }, { name: "robots", content: "noindex" }] }),
  validateSearch: (search: Record<string, unknown>): { from?: string } => ({
    from: typeof search.from === "string" ? search.from : undefined,
  }),
  beforeLoad: redirectIfSignedIn,
  component: LoginPage,
});

function LoginPage() {
  const navigate = useNavigate();
  const { from } = Route.useSearch();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [unverified, setUnverified] = useState(false);
  const [resent, setResent] = useState(false);

  async function resend() {
    await fetch(`${API}/auth/resend-verification`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    }).catch(() => {});
    setResent(true);
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await fetch(`${API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email, password }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setUnverified(res.status === 403);
        setResent(false);
        setError(data.detail ?? "Login failed");
        return;
      }
      // Return to the page the user was sent here from (guard open redirects).
      const dest = from && from.startsWith("/") && !from.startsWith("//") ? from : "/dashboard";
      navigate({ href: dest });
    } catch {
      setError("Could not reach the server");
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthLayout title="Welcome back" subtitle="Sign in to your OpenPing workspace.">
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        <label className={authLabel}>
          Email
          <input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required className={authInput} />
        </label>
        <label className={authLabel}>
          Password
          <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required className={authInput} />
        </label>
        {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-sm text-[var(--op-bad)]">{error}</p>}
        {unverified && (
          <button type="button" className={authSecondary} onClick={resend} disabled={resent}>
            {resent ? "Verification email sent" : "Resend verification email"}
          </button>
        )}
        <button type="submit" className={`${authPrimary} mt-2`} disabled={loading}>
          {loading ? "Signing in…" : "Sign in"}
        </button>
        <p className="m-0 mt-2 text-center text-sm text-[var(--op-muted)]">
          Don&apos;t have an account?{" "}
          <Link to="/signup" className={authLink}>
            Create one
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
