import Link from "next/link";
import { redirect } from "next/navigation";
import { auth } from "@/auth";
import { fetchExportState } from "@/lib/api-server";
import { getT } from "@/lib/i18n-server";
import type { ExportOrder, ExportState } from "@/lib/types";
import { ExportButton } from "./export-button";
import { SendButton } from "./send-button";

function OrderRows({ orders, erp }: { orders: ExportOrder[]; erp?: string | null }) {
  return (
    <table className="w-full border-collapse text-left text-xs">
      <tbody>
        {orders.map((o) => (
          <tr key={o.order_id} className="border-b border-line-soft align-top">
            <td className="py-1.5 pr-3 font-mono text-ink">{o.order_id}</td>
            <td className="py-1.5 pr-3 text-ink-soft">{o.order_date}</td>
            <td className="py-1.5 pr-3 text-ink">{o.customer_name}</td>
            <td className="py-1.5 pr-3 text-ink-soft">{o.customer_po ?? "—"}</td>
            <td className="py-1.5 text-ink-soft">
              {o.lines.map((l) => `${l.quantity} × ${l.sku}`).join(", ")}
              {o.erp_error && (
                <p className="mt-1 text-brick">
                  {erp}: {o.erp_error}
                </p>
              )}
            </td>
            {o.erp_ref && <td className="py-1.5 pl-3 font-mono text-sage">{o.erp_ref}</td>}
            {erp && !o.erp_ref && (
              <td className="py-1.5 pl-3">
                <SendButton orderId={o.order_id} />
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default async function ExportPage() {
  const session = await auth();
  const t = await getT();
  const user = session?.user as { orgId?: string; role?: string } | undefined;
  // authorisation is the API's; this only spares a reviewer the round trip
  if (!user?.orgId || user.role !== "admin") redirect("/");

  let state: ExportState | null = null;
  let error: string | null = null;
  try {
    state = await fetchExportState();
  } catch (e) {
    error = e instanceof Error ? e.message : "unknown error";
  }

  return (
    <main className="mx-auto min-h-screen max-w-5xl px-6 py-10">
      <header className="mb-8 flex items-baseline justify-between border-b border-line pb-5">
        <div>
          <h1 className="text-xl font-medium text-ink">{t("export.title")}</h1>
          <p className="mt-0.5 text-sm text-ink-soft">
            {t("export.subtitle")}
          </p>
        </div>
        <Link href="/" className="text-xs text-ink-faint underline underline-offset-2 hover:text-ink-soft">
          {t("nav.back")}
        </Link>
      </header>

      {error || !state ? (
        <p className="font-mono text-sm text-ink-soft">{error}</p>
      ) : (
        <div className="flex flex-col gap-8">
          <section>
            <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
              {t("export.waiting", { n: state.waiting.length })}
            </p>
            {state.waiting.length > 0 ? (
              <>
                {state.erp && (
                  <p className="mb-2 text-xs text-ink-soft">
                    {t("export.erp_waiting", { erp: state.erp })}
                  </p>
                )}
                <OrderRows orders={state.waiting} erp={state.erp} />
                <ExportButton profiles={state.profiles} />
              </>
            ) : (
              <p className="text-sm text-ink-faint">{t("export.nothing")}</p>
            )}
          </section>

          {state.changed.length > 0 && (
            <section>
              <p className="mb-1 text-[11px] uppercase tracking-wide text-brick">
                {t("export.changed")}
              </p>
              <p className="mb-2 text-xs text-ink-soft">
                {t("export.changed_note")}
              </p>
              <OrderRows orders={state.changed} />
            </section>
          )}

          {state.sent.length > 0 && (
            <section>
              <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
                {t("export.sent", { erp: state.erp ?? "ERP" })}
              </p>
              <OrderRows orders={state.sent} />
            </section>
          )}

          <section>
            <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
              {t("export.past")}
            </p>
            {state.batches.length === 0 ? (
              <p className="text-sm text-ink-faint">{t("export.none")}</p>
            ) : (
              <ul className="text-xs">
                {state.batches.map((b) => (
                  <li key={b.id} className="flex items-baseline gap-3 border-b border-line-soft py-1.5">
                    <span className="font-mono text-ink-soft">
                      {b.created_at.replace("T", " ").slice(0, 16)} UTC
                    </span>
                    <span className="text-ink">
                      {b.order_count} order{b.order_count === 1 ? "" : "s"} · {b.profile}
                    </span>
                    <span className="text-ink-faint">{b.created_by}</span>
                    <a
                      href={`/export/download/${b.id}`}
                      className="ml-auto text-ink-soft underline underline-offset-2 hover:text-ink"
                    >
                      {t("export.again")}
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <p className="text-[11px] text-ink-faint">
            {t("export.unverified")}
          </p>
        </div>
      )}
    </main>
  );
}
