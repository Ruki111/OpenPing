import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { EyeIcon, EyeOffIcon } from "lucide-react";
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
  const [showPassword, setShowPassword] = useState(false);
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
        const needsVerify = res.status === 403;
        setUnverified(needsVerify);
        setResent(false);
        if (needsVerify) {
          setError("Your email isn’t verified yet. Open the link we sent, or ask for a new one.");
        } else if (res.status === 401) {
          setError("That email or password doesn’t look right. Try again.");
        } else {
          setError(typeof data.detail === "string" ? data.detail : "Couldn’t sign you in. Try again.");
        }
        return;
      }
      // Return to the page the user was sent here from (guard open redirects).
      const dest = from && from.startsWith("/") && !from.startsWith("//") ? from : "/dashboard";
      navigate({ href: dest });
    } catch {
      setError("Could not reach the server. Check your connection and try again.");
    } finally {
      setLoading(false);
    }
  }

  const passwordId = "login-password";

  return (
    <AuthLayout title="Welcome back" subtitle="Sign in to continue to OpenPing.">
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        <label className={authLabel}>
          Email
          <input
            type="email"
            autoComplete="email"
            autoFocus
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className={authInput}
          />
        </label>
        <div className={authLabel}>
          <label htmlFor={passwordId} className="leading-tight">Password</label>
          <div className="relative mt-auto">
            <input
              id={passwordId}
              type={showPassword ? "text" : "password"}
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              className={`${authInput} pr-11`}
            />
            <button
              type="button"
              onClick={() => setShowPassword((v) => !v)}
              className="absolute top-1/2 right-2.5 flex size-8 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent text-[var(--op-muted)] hover:text-[var(--op-ink)]"
              aria-label={showPassword ? "Hide password" : "Show password"}
            >
              {showPassword ? <EyeOffIcon className="size-4" /> : <EyeIcon className="size-4" />}
            </button>
          </div>
        </div>

        {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-sm text-[var(--op-bad)]">{error}</p>}

        {unverified && (
          <button type="button" className={authSecondary} onClick={resend} disabled={resent}>
            {resent ? "New link sent — check your inbox" : "Send a new verification link"}
          </button>
        )}

        <button type="submit" className={`${authPrimary} mt-2`} disabled={loading}>
          {loading ? "Signing in…" : "Sign in"}
        </button>

        <p className="m-0 mt-2 text-center text-sm text-[var(--op-muted)]">
          Don&apos;t have an account?{" "}
          <Link to="/signup" className={authLink}>
            Create an account
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
