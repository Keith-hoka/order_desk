"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { sendOrderAction } from "../actions";
import { useT } from "../locale";

/** Queue writing one waiting order into the org's own system again. */
export function SendButton({ orderId }: { orderId: string }) {
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  const t = useT();

  function run() {
    setError(null);
    startTransition(async () => {
      const result = await sendOrderAction(orderId);
      if ("error" in result) setError(result.error);
      else router.refresh();
    });
  }

  return (
    <span>
      <button
        onClick={run}
        disabled={pending}
        className="text-ink-soft underline underline-offset-2 enabled:hover:text-ink disabled:opacity-40"
      >
        {pending ? t("export.sending") : t("export.send_again")}
      </button>
      {error && <span className="ml-2 text-brick">{error}</span>}
    </span>
  );
}
