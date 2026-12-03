import Link from "next/link";
import { redirect } from "next/navigation";
import { auth } from "@/auth";
import { fetchAudit } from "@/lib/api-server";
import type { AuditEvent } from "@/lib/types";

/** `2026-12-01 09:30:12` in UTC: one unambiguous clock for every reader. */
function when(iso: string): string {
  return new Date(iso).toISOString().replace("T", " ").slice(0, 19);
}

/** The event's detail as `key: value` pairs, skipping the empty ones. */
function summary(detail: Record<string, unknown>): string {
  return Object.entries(detail)
    .filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`)
    .join(" · ");
}

export default async function AuditPage() {
  const session = await auth();
  const user = session?.user as { orgId?: string; role?: string } | undefined;

  // authorisation on the server -- hiding the nav link is not authorisation
  if (!user?.orgId || user.role !== "admin") redirect("/");

  let events: AuditEvent[] = [];
  let error: string | null = null;
  try {
    events = await fetchAudit();
  } catch (e) {
    error = e instanceof Error ? e.message : "unknown error";
  }

  return (
    <main className="mx-auto min-h-screen max-w-5xl px-6 py-10">
      <header className="mb-8 flex items-baseline justify-between border-b border-line pb-5">
        <div>
          <h1 className="text-xl font-medium text-ink">Audit trail</h1>
          <p className="mt-0.5 text-sm text-ink-soft">
            Who did what in <span className="font-mono">{user.orgId}</span>, newest first
          </p>
        </div>
        <Link
          href="/"
          className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
        >
          Back to queue
        </Link>
      </header>

      {error ? (
        <p className="font-mono text-sm text-ink-soft">{error}</p>
      ) : events.length === 0 ? (
        <p className="text-sm text-ink-faint">Nothing has been recorded yet.</p>
      ) : (
        <table className="w-full border-collapse text-left">
          <thead>
            <tr className="border-b border-line text-[11px] uppercase tracking-wide text-ink-faint">
              <th className="py-2 pr-4 font-normal">When (UTC)</th>
              <th className="py-2 pr-4 font-normal">Who</th>
              <th className="py-2 pr-4 font-normal">Action</th>
              <th className="py-2 pr-4 font-normal">Item</th>
              <th className="py-2 font-normal">Detail</th>
            </tr>
          </thead>
          <tbody>
            {events.map((e, i) => (
              <tr key={i} className="border-b border-line align-top">
                <td className="whitespace-nowrap py-2 pr-4 font-mono text-xs text-ink-soft">
                  {when(e.at)}
                </td>
                <td className="py-2 pr-4 text-xs text-ink">{e.actor}</td>
                <td className="whitespace-nowrap py-2 pr-4 font-mono text-xs text-ink">
                  {e.action}
                </td>
                <td className="whitespace-nowrap py-2 pr-4 font-mono text-xs text-ink-soft">
                  {e.target ?? "—"}
                </td>
                <td className="py-2 text-xs text-ink-soft">{summary(e.detail)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
