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
  const [changed, setChanged] = useState(false);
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
        const data = await res.json().catch(() => ({}));
        if (res.ok) {
          // Confirming a changed email doesn't sign in; see AuthService.verify_email.
          if (data.signed_in === false) setChanged(true);
          else navigate({ to: "/onboarding", replace: true });
          return;
        }
        setError(data.detail ?? "Verification failed");
      })
      .catch(() => setError("Could not reach the server"));
  }, [navigate, token]);

  return (
    <AuthLayout
      title={error ? "Could not verify" : changed ? "Email changed" : "Verifying your email…"}
      subtitle={error || (changed ? "Sign in with your new email and your password." : "Hold on while we confirm your link.")}
    >
      {(error || changed) && (
        <Link to="/login" className={authLink}>
          Go to sign in
        </Link>
      )}
    </AuthLayout>
  );
}
