"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { API } from "@/lib/api";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export default function VerifyEmailPage() {
  const router = useRouter();
  const [error, setError] = useState("");
  // The link is single use, so a dev-mode double effect must not spend it twice.
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const token = new URLSearchParams(window.location.search).get("token");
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
          router.replace("/onboarding");
          return;
        }
        const data = await res.json().catch(() => ({}));
        setError(data.detail ?? "Verification failed");
      })
      .catch(() => setError("Could not reach the server"));
  }, [router]);

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>{error ? "Could not verify" : "Verifying your email…"}</CardTitle>
          {error && <CardDescription>{error}</CardDescription>}
        </CardHeader>
        {error && (
          <CardContent>
            <Link href="/login" className="text-sm text-primary underline">
              Go to sign in
            </Link>
          </CardContent>
        )}
      </Card>
    </div>
  );
}
