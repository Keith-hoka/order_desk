"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { createExportBatchAction } from "../actions";
import { useT } from "../locale";
import type { ExportProfile } from "@/lib/types";

/** Take every waiting order into a batch and download its file. The batch is
 *  made first, on the server; the download is then a plain link to it, so a
 *  failed download can be repeated without exporting anything twice. */
export function ExportButton({ profiles }: { profiles: ExportProfile[] }) {
  const [profile, setProfile] = useState(profiles[0]?.name ?? "generic");
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  const t = useT();
  const chosen = profiles.find((p) => p.name === profile);

  function run() {
    setError(null);
    startTransition(async () => {
      const result = await createExportBatchAction(profile);
      if ("error" in result) {
        setError(result.error);
        return;
      }
      window.location.href = `/export/download/${result.id}`;
      router.refresh();
    });
  }

  return (
    <div className="mt-3">
      <div className="flex items-center gap-2">
        <select
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
          className="rounded border border-line bg-surface px-2 py-1.5 text-sm text-ink"
        >
          {profiles.map((p) => (
            <option key={p.name} value={p.name}>
              {p.label}
            </option>
          ))}
        </select>
        <button
          onClick={run}
          disabled={pending}
          className="rounded-lg border border-line bg-surface px-4 py-2 text-sm text-ink transition enabled:hover:border-ink-faint disabled:opacity-40"
        >
          {pending ? t("export.exporting") : t("export.download")}
        </button>
      </div>
      {chosen?.note && <p className="mt-2 text-xs text-ink-faint">{chosen.note}</p>}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </div>
  );
}
