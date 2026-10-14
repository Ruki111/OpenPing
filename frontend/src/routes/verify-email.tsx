import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { API } from "@/lib/api";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export const Route = createFileRoute("/verify-email")({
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
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>{error ? "Could not verify" : "Verifying your email…"}</CardTitle>
          {error && <CardDescription>{error}</CardDescription>}
        </CardHeader>
        {error && (
          <CardContent>
            <Link to="/login" className="text-sm text-primary underline">
              Go to sign in
            </Link>
          </CardContent>
        )}
      </Card>
    </div>
  );
}
