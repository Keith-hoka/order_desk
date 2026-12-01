import Link from "next/link";
import { redirect } from "next/navigation";
import { auth, signIn, ssoEnabled, ssoName } from "@/auth";
import { getT } from "@/lib/i18n-server";
import { LocaleSwitcher } from "../locale";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; reason?: string }>;
}) {
  const session = await auth();
  if (session?.user) redirect("/");
  const { error, reason } = await searchParams;
  const t = await getT();

  async function sso() {
    "use server";
    await signIn("oidc", { redirectTo: "/" });
  }

  async function login(formData: FormData) {
    "use server";
    try {
      await signIn("credentials", {
        email: formData.get("email"),
        password: formData.get("password"),
        redirectTo: "/",
      });
    } catch (e) {
      // next-auth throws a redirect on success; rethrow it
      if ((e as { digest?: string })?.digest?.startsWith("NEXT_REDIRECT")) throw e;
      // a wrong password is CredentialsSignin; anything else means the API
      // could not be asked
      const failure = e as { type?: string; code?: string };
      if (failure?.code === "locked") redirect("/login?error=locked");
      const wrong = failure?.type === "CredentialsSignin";
      redirect(wrong ? "/login?error=1" : "/login?error=unavailable");
    }
  }

  return (
    <main className="grid min-h-screen place-items-center px-6">
      <div className="w-full max-w-sm">
        <div className="mb-1 flex items-baseline justify-between">
          <h1 className="text-xl font-medium text-ink">order_desk</h1>
          <LocaleSwitcher />
        </div>
        <p className="mt-0.5 mb-8 text-sm text-ink-soft">{t("login.title")}</p>

        <form action={login} className="flex flex-col gap-3">
          <input
            name="email"
            type="email"
            required
            placeholder="you@company.com"
            className="rounded border border-line px-3 py-2 text-sm text-ink outline-none focus:border-ship"
          />
          <input
            name="password"
            type="password"
            required
            placeholder={t("login.password")}
            className="rounded border border-line px-3 py-2 text-sm text-ink outline-none focus:border-ship"
          />
          {error && (
            <p className="text-sm text-brick">
              {error === "unavailable"
                ? t("login.unavailable")
                : error === "locked"
                  ? t("login.locked")
                : error === "sso"
                  ? t("login.sso_refused", { reason: reason ?? "—" })
                  : t("login.invalid")}
            </p>
          )}
          <button
            type="submit"
            className="mt-1 rounded bg-ship px-3 py-2 text-sm font-medium text-white hover:opacity-90"
          >
            {t("login.submit")}
          </button>
        </form>

        {ssoEnabled && (
          <form action={sso} className="mt-3">
            <button
              type="submit"
              className="w-full rounded border border-line px-3 py-2 text-sm text-ink hover:border-ink-faint"
            >
              {t("login.sso", { name: ssoName })}
            </button>
          </form>
        )}

        <p className="mt-4 text-sm text-ink-soft">
          {t("login.no_account")}{" "}
          <Link href="/signup" className="underline underline-offset-2 hover:text-ink">
            {t("login.create")}
          </Link>
        </p>

        <div className="mt-8 rounded border border-line bg-paper-soft p-4">
          <p className="mb-2 text-xs font-medium text-ink-soft">Demo accounts</p>
          <p className="font-mono text-xs text-ink-faint">
            demo-admin@order-desk.test · demo1234
          </p>
          <p className="font-mono text-xs text-ink-faint">
            demo-reviewer@order-desk.test · demo1234
          </p>
          <p className="mt-2 text-xs text-ink-faint">
            Both belong to the demo org, which owns the sample review queue.
          </p>
        </div>
      </div>
    </main>
  );
}
