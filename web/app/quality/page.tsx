import Link from "next/link";
import { redirect } from "next/navigation";
import { auth } from "@/auth";
import { fetchQuality } from "@/lib/api-server";
import { getT } from "@/lib/i18n-server";
import type { QualityWeek } from "@/lib/types";

function share(part: number, whole: number): string {
  return whole === 0 ? "—" : `${Math.round((100 * part) / whole)}%`;
}

/** What the reviewers had to do, week by week: the system's score on this
 *  org's own orders, read from what actually happened. */
export default async function QualityPage() {
  const session = await auth();
  const t = await getT();
  const user = session?.user as { orgId?: string; role?: string } | undefined;
  // authorisation is the API's; this only spares a reviewer the round trip
  if (!user?.orgId || user.role !== "admin") redirect("/");

  let weeks: QualityWeek[] = [];
  let error: string | null = null;
  try {
    weeks = await fetchQuality();
  } catch (e) {
    error = e instanceof Error ? e.message : "unknown error";
  }

  return (
    <main className="mx-auto min-h-screen max-w-5xl px-6 py-10">
      <header className="mb-8 flex items-baseline justify-between border-b border-line pb-5">
        <div>
          <h1 className="text-xl font-medium text-ink">{t("quality.title")}</h1>
          <p className="mt-0.5 text-sm text-ink-soft">{t("quality.subtitle")}</p>
        </div>
        <Link href="/" className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft">
          {t("nav.back")}
        </Link>
      </header>

      {error ? (
        <p className="font-mono text-sm text-ink-soft">{error}</p>
      ) : weeks.length === 0 ? (
        <p className="text-sm text-ink-faint">{t("quality.none")}</p>
      ) : (
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-line text-[11px] uppercase tracking-wide text-ink-faint">
              <th className="py-2 pr-4 font-normal">{t("quality.week")}</th>
              <th className="py-2 pr-4 text-right font-normal">{t("quality.orders")}</th>
              <th className="py-2 pr-4 text-right font-normal">{t("quality.untouched")}</th>
              <th className="py-2 pr-4 text-right font-normal">{t("quality.lines_filled")}</th>
              <th className="py-2 pr-4 text-right font-normal">{t("quality.fields_corrected")}</th>
              <th className="py-2 text-right font-normal">{t("quality.unread")}</th>
            </tr>
          </thead>
          <tbody>
            {weeks.map((w) => (
              <tr key={w.week} className="border-b border-line-soft">
                <td className="py-2 pr-4 font-mono text-ink-soft">{w.week}</td>
                <td className="py-2 pr-4 text-right text-ink">{w.orders}</td>
                <td className="py-2 pr-4 text-right text-ink">
                  {share(w.untouched, w.orders)}{" "}
                  <span className="text-xs text-ink-faint">({w.untouched})</span>
                </td>
                <td className="py-2 pr-4 text-right text-ink">
                  {share(w.lines - w.lines_picked, w.lines)}{" "}
                  <span className="text-xs text-ink-faint">
                    ({w.lines - w.lines_picked}/{w.lines})
                  </span>
                </td>
                <td className="py-2 pr-4 text-right text-ink">{w.fields_corrected}</td>
                <td className={`py-2 text-right ${w.unread > 0 ? "text-brick" : "text-ink-faint"}`}>
                  {w.unread}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="mt-6 text-[11px] text-ink-faint">{t("quality.note")}</p>
    </main>
  );
}
