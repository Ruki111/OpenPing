import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { API } from "@/lib/api";
import { AuthLayout, authLink } from "@/components/auth-layout";

export const Route = createFileRoute("/verify-email")({
  // Sign-in pages stay out of search results.
  head: () => ({ meta: [{ title: "Verify email · OpenPing" }, { name: "robots", content: "noindex" }] }),
  validateSearch: (search: Record<string, unknown>): { token?: string } => ({
    token: typeof search.token === "string" ? search.token : undefined,
  }),
  component: VerifyEmailPage,
});

function VerifyEmailPage() {
  const navigate = useNavigate();
  const { token } = Route.useSearch();
  const [error, setError] = useState("");
  // The link is single use, so a dev-mode double effect must not spend it twice.
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    if (!token) {
      setError("This verification link is missing its token.");
      return;
    }
    fetch(`${API}/auth/verify-email`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ token }),
    })
      .then(async (res) => {
        if (res.ok) {
          navigate({ to: "/onboarding", replace: true });
          return;
        }
        const data = await res.json().catch(() => ({}));
        setError(data.detail ?? "Verification failed");
      })
      .catch(() => setError("Could not reach the server"));
  }, [navigate, token]);

  return (
    <AuthLayout title={error ? "Could not verify" : "Verifying your email…"} subtitle={error || "Hold on while we confirm your link."}>
      {error && (
        <Link to="/login" className={authLink}>
          Go to sign in
        </Link>
      )}
    </AuthLayout>
  );
}
