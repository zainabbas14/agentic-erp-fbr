"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AuthShell } from "@/components/AuthShell";
import { Alert, Button, errorText, Field } from "@/components/ui";
import { useAuth } from "@/lib/auth";

function AcceptInviteForm() {
  const token = useSearchParams().get("token") ?? "";
  const { acceptInvite } = useAuth();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const full_name = String(f.get("full_name") || "").trim();
    setBusy(true);
    setError(null);
    try {
      await acceptInvite({ token, password: String(f.get("password")), ...(full_name && { full_name }) });
      router.replace("/dashboard");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  if (!token) return <Alert>This invite link is missing its token.</Alert>;

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      {error && <Alert>{error}</Alert>}
      <Field label="Your name" name="full_name" autoComplete="name" hint="Skip if you already have an account" />
      <Field
        label="Password"
        name="password"
        type="password"
        required
        hint="New here: choose one (10+ characters). Existing account: your current password."
      />
      <Button type="submit" disabled={busy} className="w-full">
        {busy ? "Joining…" : "Join business"}
      </Button>
    </form>
  );
}

export default function AcceptInvitePage() {
  return (
    <AuthShell title="You've been invited" subtitle="Join your team's workspace.">
      <Suspense>
        <AcceptInviteForm />
      </Suspense>
    </AuthShell>
  );
}
