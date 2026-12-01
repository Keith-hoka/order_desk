import Link from "next/link";
import { auth, signOut } from "@/auth";
import { fetchExceptions, fetchJobs, getMailbox } from "@/lib/api-server";
import { getT } from "@/lib/i18n-server";
import { LocaleSwitcher } from "./locale";
import { ReviewQueue } from "./review-queue";
import type { Job, MailboxSetting, ReviewItem } from "@/lib/types";

async function SignOutButton({ label }: { label: string }) {
  async function doSignOut() {
    "use server";
    await signOut({ redirectTo: "/login" });
  }
  return (
    <form action={doSignOut}>
      <button
        type="submit"
        className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
      >
        {label}
      </button>
    </form>
  );
}

export default async function Page() {
  const session = await auth();
  const t = await getT();
  const user = session?.user as
    | { email?: string | null; orgId?: string; role?: string }
    | undefined;

  let items: ReviewItem[] = [];
  let mailbox: MailboxSetting = { configured: false, host: null, address: null };
  let jobs: Job[] = [];
  let error: string | null = null;
  try {
    [items, mailbox, jobs] = await Promise.all([fetchExceptions(), getMailbox(), fetchJobs()]);
  } catch (e) {
    error = e instanceof Error ? e.message : "unknown error";
  }

  const flaggedCount = items.filter((it) => it.priority > 0).length;

  return (
    <main className="mx-auto min-h-screen max-w-6xl px-6 py-10">
      <header className="mb-8 flex items-baseline justify-between border-b border-line pb-5">
        <div>
          <h1 className="text-xl font-medium text-ink">{t("app.title")}</h1>
          <p className="mt-0.5 text-sm text-ink-soft">
            {t("app.subtitle")}
          </p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <p className="font-mono text-sm text-ink-faint">
            {t("app.counts", { flagged: flaggedCount, clean: items.length - flaggedCount })}
          </p>
          <p className="text-xs text-ink-faint">
            {user?.email}
            {user?.orgId && (
              <>
                {" · "}
                <span className="font-mono">{user.orgId}</span>
                {" · "}
                {user.role}
              </>
            )}
          </p>
          <div className="flex items-baseline gap-3">
            <Link
              href="/settings"
              className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
            >
              {t("nav.settings")}
            </Link>
            {user?.role === "admin" && (
              <Link
                href="/export"
                className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
              >
                {t("nav.export")}
              </Link>
            )}
            {user?.role === "admin" && (
              <Link
                href="/quality"
                className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
              >
                {t("nav.quality")}
              </Link>
            )}
            {user?.role === "admin" && (
              <Link
                href="/audit"
                className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
              >
                {t("nav.audit")}
              </Link>
            )}
            {user?.role === "admin" && (
              <Link
                href="/members"
                className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft"
              >
                {t("nav.members")}
              </Link>
            )}
            <LocaleSwitcher />
            <SignOutButton label={t("nav.signout")} />
          </div>
        </div>
      </header>

      {error ? (
        <div className="grid place-items-center py-20 px-6">
          <div className="max-w-md text-center">
            <p className="mb-2 text-ink">{t("app.unreachable")}</p>
            <p className="font-mono text-sm text-ink-soft">{error}</p>
            <p className="mt-4 text-sm text-ink-faint">
              Start the API and set API_BASE and JWT_SECRET in .env.local.
            </p>
          </div>
        </div>
      ) : (
        <ReviewQueue items={items} mailbox={mailbox} jobs={jobs} />
      )}
    </main>
  );
}
