"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Alert, Button, cx, errorText } from "@/components/ui";
import { useAuth } from "@/lib/auth";

/** Creates a private sandbox business filled with sample data and logs the visitor in. */
export function DemoButton({
  className,
  label = "Try the live demo",
  variant = "primary",
}: {
  className?: string;
  label?: string;
  variant?: "primary" | "ghost";
}) {
  const { startDemo } = useAuth();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function go() {
    setBusy(true);
    setError(null);
    try {
      await startDemo();
      router.replace("/dashboard");
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <Button type="button" variant={variant} onClick={go} disabled={busy} className={cx("w-full", className)}>
        {busy ? "Setting up your sandbox…" : label}
      </Button>
      {error && <Alert>{error}</Alert>}
    </div>
  );
}
