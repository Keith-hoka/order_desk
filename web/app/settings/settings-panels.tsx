"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import {
  clearInboundTokenAction,
  deleteAliasAction,
  rotateInboundTokenAction,
  saveSsoDomainAction,
  verifySsoDomainAction,
  saveErpAction,
  saveMailboxAction,
  saveSlackWebhookAction,
  syncErpAction,
  testErpAction,
} from "../actions";
import type {
  AliasInfo,
  ErpConnection,
  ImportResult,
  InboundTokenStatus,
  MailboxSetting,
  SsoDomainStatus,
  WebhookSetting,
} from "@/lib/types";

function ConfiguredBadge() {
  return (
    <span className="mr-2 rounded bg-sage-bg px-1.5 py-0.5 font-mono text-[11px] text-sage">
      ✓ configured
    </span>
  );
}

/** The org's mailbox: the queue's Extract button pulls recent unseen emails
 *  from it. Stored server-side so a customer never needs .env access. */
function MailboxPanel({ mailbox, isAdmin }: { mailbox: MailboxSetting; isAdmin: boolean }) {
  const [host, setHost] = useState("");
  const [address, setAddress] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();

  function save(h: string, a: string, p: string) {
    setError(null);
    startTransition(async () => {
      const result = await saveMailboxAction(h, a, p);
      if ("error" in result) {
        setError(result.error);
        return;
      }
      setHost("");
      setAddress("");
      setPassword("");
      router.refresh();
    });
  }

  return (
    <section className="rounded-lg border border-line bg-surface p-4">
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        Mailbox — where Extract pulls emails from
      </p>
      <p className="mb-3 text-xs text-ink-soft">
        {mailbox.configured && mailbox.source === "org" && <ConfiguredBadge />}
        {mailbox.configured ? (
          <>
            pulling from <span className="font-mono">{mailbox.address}</span> via{" "}
            <span className="font-mono">{mailbox.host}</span>
            {mailbox.source === "server" && " (server-configured fallback)"}
          </>
        ) : (
          "not configured — the Extract button on the queue is disabled"
        )}
      </p>
      {/* an org-level mailbox is set: the form stays hidden until Clear.
          over the server fallback the form remains, or the org could never
          configure its own mailbox */}
      {isAdmin ? (
        mailbox.configured && mailbox.source === "org" ? (
          <button
            onClick={() => save("", "", "")}
            disabled={pending}
            className="rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-soft transition enabled:hover:border-ink-faint disabled:opacity-40"
          >
            {pending ? "Clearing…" : "Clear"}
          </button>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder="Mailbox address"
                autoComplete="username"
                className="min-w-0 flex-1 rounded border border-line px-2 py-1.5 text-sm text-ink outline-none focus:border-ship"
              />
              <input
                value={host}
                onChange={(e) => setHost(e.target.value)}
                placeholder="IMAP host, e.g. imap.gmail.com"
                className="min-w-0 flex-1 rounded border border-line px-2 py-1.5 text-sm text-ink outline-none focus:border-ship"
              />
              <input
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="App password — NOT your email password"
                type="password"
                autoComplete="current-password"
                className="min-w-0 flex-1 rounded border border-line px-2 py-1.5 text-sm text-ink outline-none focus:border-ship"
              />
              <button
                onClick={() => save(host, address, password)}
                disabled={pending || !host.trim() || !address.trim() || !password.trim()}
                className="rounded-lg border border-line bg-surface px-4 py-2 text-sm text-ink transition enabled:hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-40"
              >
                {pending ? "Saving…" : "Save"}
              </button>
            </div>
            <p className="mt-2 rounded bg-amber-bg px-2 py-1.5 text-[11px] leading-relaxed text-amber">
              Do <strong>not</strong> enter your email login password here. Use a dedicated{" "}
              <strong>app password</strong> issued by your mail provider — for Gmail, turn on
              2-Step Verification, then create one at myaccount.google.com/apppasswords.
            </p>
          </>
        )
      ) : (
        <p className="text-[11px] text-ink-faint">an org admin can change this</p>
      )}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </section>
  );
}

/** The org's Slack webhook: approvals notify this channel. */
const BUTTON =
  "rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-soft transition enabled:hover:border-ink-faint disabled:opacity-40";
const INPUT =
  "min-w-0 flex-1 rounded border border-line px-2 py-1.5 text-sm text-ink outline-none focus:border-ship";

/** The org's own order system. Once connected, approved orders are written
 *  into it as drafts, and its products and customers can be brought in. */
function ErpPanel({ erp, isAdmin }: { erp: ErpConnection; isAdmin: boolean }) {
  const [account, setAccount] = useState("");
  const [key, setKey] = useState("");
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();

  function save(kind: string, a: string, k: string) {
    setNote(null);
    startTransition(async () => {
      const result = await saveErpAction(kind, a, k);
      if ("error" in result) {
        setNote({ ok: false, text: result.error });
        return;
      }
      setAccount("");
      setKey("");
      router.refresh();
    });
  }

  function test() {
    setNote(null);
    startTransition(async () => {
      const result = await testErpAction();
      setNote({ ok: result.ok, text: result.detail });
    });
  }

  function sync() {
    setNote(null);
    startTransition(async () => {
      const result = await syncErpAction();
      setNote(
        "error" in result
          ? { ok: false, text: result.error }
          : { ok: true, text: "Sync queued — products and customers arrive in a moment" }
      );
    });
  }

  return (
    <section className="rounded-lg border border-line bg-surface p-4">
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        Order system — approved orders are written straight into it
      </p>
      <p className="mb-3 text-xs text-ink-soft">
        {erp.configured ? (
          <>
            <ConfiguredBadge />
            {erp.name} · API id <span className="font-mono">{erp.account}</span>. Orders arrive
            there as Parked drafts at {erp.name}&apos;s own prices; your staff place them.
          </>
        ) : (
          "not connected — approved orders wait on the Export page for a CSV download"
        )}
      </p>
      {isAdmin ? (
        erp.configured ? (
          <div className="flex flex-wrap gap-2">
            <button onClick={test} disabled={pending} className={BUTTON}>
              Test connection
            </button>
            <button onClick={sync} disabled={pending} className={BUTTON}>
              Bring in products and customers
            </button>
            <button onClick={() => save("", "", "")} disabled={pending} className={BUTTON}>
              Disconnect
            </button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-ink">Unleashed</span>
            <input
              value={account}
              onChange={(e) => setAccount(e.target.value)}
              placeholder="API id"
              autoComplete="off"
              className={INPUT}
            />
            <input
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder="API key"
              type="password"
              autoComplete="off"
              className={INPUT}
            />
            <button
              onClick={() => save("unleashed", account, key)}
              disabled={pending || !account.trim() || !key.trim()}
              className={BUTTON}
            >
              {pending ? "Saving…" : "Connect"}
            </button>
          </div>
        )
      ) : (
        <p className="text-[11px] text-ink-faint">an org admin can change this</p>
      )}
      {note && (
        <p className={`mt-2 text-xs ${note.ok ? "text-sage" : "text-brick"}`}>{note.text}</p>
      )}
    </section>
  );
}

function SlackPanel({ webhook, isAdmin }: { webhook: WebhookSetting; isAdmin: boolean }) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();

  function save(next: string) {
    setError(null);
    startTransition(async () => {
      const result = await saveSlackWebhookAction(next);
      if ("error" in result) {
        setError(result.error);
        return;
      }
      setUrl("");
      router.refresh();
    });
  }

  return (
    <section className="rounded-lg border border-line bg-surface p-4">
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        Slack notifications — your org&apos;s incoming-webhook URL
      </p>
      <p className="mb-3 text-xs text-ink-soft">
        {webhook.configured && <ConfiguredBadge />}
        {webhook.configured ? (
          <>
            notifying <span className="font-mono">{webhook.masked}</span>
          </>
        ) : (
          "not configured — approvals fall back to the server-wide webhook, if one is set"
        )}
      </p>
      {isAdmin ? (
        webhook.configured ? (
          <button
            onClick={() => save("")}
            disabled={pending}
            className="rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-soft transition enabled:hover:border-ink-faint disabled:opacity-40"
          >
            {pending ? "Clearing…" : "Clear"}
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://hooks.slack.com/services/…"
              className="min-w-0 flex-1 rounded border border-line px-2 py-1.5 text-sm text-ink outline-none focus:border-ship"
            />
            <button
              onClick={() => save(url)}
              disabled={pending || url.trim() === ""}
              className="rounded-lg border border-line bg-surface px-4 py-2 text-sm text-ink transition enabled:hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-40"
            >
              {pending ? "Saving…" : "Save"}
            </button>
          </div>
        )
      ) : (
        <p className="text-[11px] text-ink-faint">an org admin can change this</p>
      )}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </section>
  );
}

/** Inbound email by webhook: the mail provider POSTs each email to a URL
 *  that carries the org's token. The URL is shown once, when it is created --
 *  only a hash of the token is kept, so it cannot be shown again. */
function InboundPanel({ inbound, isAdmin }: { inbound: InboundTokenStatus; isAdmin: boolean }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  const button =
    "rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink transition enabled:hover:border-ink-faint disabled:opacity-40";

  function rotate() {
    if (
      inbound.configured &&
      !window.confirm("Create a new URL? The current one stops working at once.")
    ) {
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await rotateInboundTokenAction();
      if ("error" in result) {
        setError(result.error);
        return;
      }
      setUrl(result.url);
      router.refresh();
    });
  }

  function turnOff() {
    if (!window.confirm("Turn the webhook off? Emails sent to the current URL will be refused.")) {
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await clearInboundTokenAction();
      if ("error" in result) {
        setError(result.error);
        return;
      }
      setUrl(null);
      router.refresh();
    });
  }

  return (
    <section className="rounded-lg border border-line bg-surface p-4">
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        Inbound email — have your mail provider forward orders here
      </p>
      <p className="mb-3 text-xs text-ink-soft">
        {inbound.configured && <ConfiguredBadge />}
        {inbound.configured
          ? "emails posted to your webhook URL are extracted into the queue, each one once"
          : "not configured — orders arrive only when someone clicks Extract on the queue"}
      </p>
      {url && (
        <div className="mb-3 rounded border border-amber bg-amber-bg p-3">
          <p className="mb-1 text-xs font-medium text-amber">
            Copy this URL now — it is shown only once.
          </p>
          <input
            readOnly
            value={url}
            onFocus={(e) => e.target.select()}
            className="w-full rounded border border-line bg-surface px-2 py-1.5 font-mono text-xs text-ink outline-none"
          />
          <p className="mt-1 text-[11px] text-ink-soft">
            Paste it into your mail provider&apos;s inbound webhook setting (Postmark: Inbound
            stream → Settings → Webhook). Anyone holding this URL can send orders to your queue.
          </p>
        </div>
      )}
      {isAdmin ? (
        <div className="flex items-center gap-2">
          <button onClick={rotate} disabled={pending} className={button}>
            {inbound.configured ? "Create a new URL" : "Create webhook URL"}
          </button>
          {inbound.configured && (
            <button onClick={turnOff} disabled={pending} className={`${button} text-ink-soft`}>
              Turn off
            </button>
          )}
        </div>
      ) : (
        <p className="text-[11px] text-ink-faint">an org admin can change this</p>
      )}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </section>
  );
}

/** The email domain whose single-sign-on users join this org: a colleague
 *  signing in through the identity provider for the first time gets a
 *  reviewer account here, with no invitation step. Typing a domain proves
 *  nothing, so a claim only takes effect once its DNS record is found. */
function SsoPanel({ sso, isAdmin }: { sso: SsoDomainStatus; isAdmin: boolean }) {
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  const button =
    "rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink transition enabled:hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-40";

  function run(action: () => Promise<{ ok: true } | { error: string }>) {
    setError(null);
    startTransition(async () => {
      const result = await action();
      if ("error" in result) {
        setError(result.error);
        return;
      }
      setDraft("");
      router.refresh();
    });
  }

  return (
    <section className="rounded-lg border border-line bg-surface p-4">
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        Single sign-on — your company&apos;s email domain
      </p>
      <p className="mb-3 text-xs text-ink-soft">
        {sso.verified && <ConfiguredBadge />}
        {sso.verified ? (
          <>
            anyone your identity provider signs in with a verified{" "}
            <span className="font-mono">@{sso.domain}</span> address joins this organisation as a
            reviewer
          </>
        ) : sso.domain ? (
          <>
            <span className="font-mono">{sso.domain}</span> is waiting for proof that it is yours —
            nobody is let in until then
          </>
        ) : (
          "not configured — members are added by an admin on the Members page"
        )}
      </p>
      {sso.domain && !sso.verified && sso.txt_value && (
        <div className="mb-3 rounded border border-amber bg-amber-bg p-3 text-xs text-ink-soft">
          <p className="mb-1 font-medium text-amber">Add this TXT record to the domain&apos;s DNS</p>
          <p>
            Name: <span className="font-mono text-ink">{sso.txt_name}</span>
          </p>
          <p>
            Value: <span className="font-mono text-ink">{sso.txt_value}</span>
          </p>
          <p className="mt-1">Then press Verify. DNS changes can take a few minutes to appear.</p>
        </div>
      )}
      {isAdmin ? (
        sso.domain ? (
          <div className="flex items-center gap-2">
            {!sso.verified && (
              <button
                onClick={() => run(verifySsoDomainAction)}
                disabled={pending}
                className={button}
              >
                {pending ? "Checking…" : "Verify"}
              </button>
            )}
            <button
              onClick={() => run(() => saveSsoDomainAction(""))}
              disabled={pending}
              className={`${button} text-ink-soft`}
            >
              Clear
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <input
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="example.com"
              className="min-w-0 flex-1 rounded border border-line px-2 py-1.5 text-sm text-ink outline-none focus:border-ship"
            />
            <button
              onClick={() => run(() => saveSsoDomainAction(draft))}
              disabled={pending || draft.trim() === ""}
              className={button}
            >
              {pending ? "Saving…" : "Save"}
            </button>
          </div>
        )
      ) : (
        <p className="text-[11px] text-ink-faint">an org admin can change this</p>
      )}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </section>
  );
}

/** The org's own products and customers: what an order's lines and sender
 *  are matched against. Loaded from the spreadsheet the business already has
 *  (an export from its accounting or inventory system); columns are found by
 *  their headers, and rows that cannot be used are listed with the reason. */
function MasterPanel({ aliases }: { aliases: AliasInfo[] }) {
  const [result, setResult] = useState<(ImportResult & { kind: string }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();

  function upload(kind: "products" | "customers", file: File | undefined) {
    if (!file) return;
    setError(null);
    setResult(null);
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    startTransition(async () => {
      const res = await fetch("/master-import", { method: "POST", body: form });
      const body = await res.json();
      if (body.error) setError(body.error);
      else setResult({ ...body, kind });
      router.refresh();
    });
  }

  function forget(alias: AliasInfo) {
    startTransition(async () => {
      const done = await deleteAliasAction(alias.mention, alias.customer_code);
      if ("error" in done) setError(done.error);
      router.refresh();
    });
  }

  const fileButton =
    "cursor-pointer rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink transition hover:border-ink-faint";
  return (
    <section className="rounded-lg border border-line bg-surface p-4">
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        Products and customers — what orders are matched against
      </p>
      <p className="mb-3 text-xs text-ink-soft">
        Upload a .xlsx or .csv exported from your own system. Existing codes are updated, new ones
        added; nothing is removed.
      </p>
      <div className={`flex items-center gap-2 ${pending ? "pointer-events-none opacity-40" : ""}`}>
        {(["products", "customers"] as const).map((kind) => (
          <label key={kind} className={fileButton}>
            Import {kind}
            <input
              type="file"
              accept=".xlsx,.csv"
              className="hidden"
              onChange={(e) => {
                upload(kind, e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </label>
        ))}
      </div>
      {result && (
        <div className="mt-3 text-xs text-ink-soft">
          <p className="text-sage">
            {result.imported} {result.kind} imported
            {result.rejected.length > 0 && `, ${result.rejected.length} rows not used:`}
          </p>
          <ul className="mt-1 max-h-32 overflow-auto">
            {result.rejected.map((r) => (
              <li key={r.row}>
                row {r.row}: {r.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      {aliases.length > 0 && (
        <div className="mt-4">
          <p className="mb-1 text-[11px] uppercase tracking-wide text-ink-faint">
            Learned from reviews — what a wording means
          </p>
          <ul className="max-h-56 overflow-auto text-xs">
            {aliases
              .filter((a) => a.source !== "catalogue")
              .map((a) => (
                <li
                  key={`${a.customer_code}|${a.mention}`}
                  className="flex items-baseline gap-2 border-t border-line-soft py-1"
                >
                  <span className="text-ink">&ldquo;{a.mention}&rdquo;</span>
                  <span className="text-ink-faint">→</span>
                  <span className="font-mono text-ink">{a.sku}</span>
                  <span className="text-ink-faint">
                    {a.customer_code ? `for ${a.customer_code}` : "for everyone"} · used {a.uses}×
                  </span>
                  <button
                    onClick={() => forget(a)}
                    className="ml-auto text-ink-faint underline hover:text-brick"
                  >
                    forget
                  </button>
                </li>
              ))}
          </ul>
        </div>
      )}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </section>
  );
}

export function SettingsPanels({
  mailbox,
  webhook,
  inbound,
  ssoDomain,
  aliases,
  erp,
  isAdmin,
}: {
  erp: ErpConnection;
  mailbox: MailboxSetting;
  webhook: WebhookSetting;
  inbound: InboundTokenStatus;
  ssoDomain: SsoDomainStatus;
  aliases: AliasInfo[];
  isAdmin: boolean;
}) {
  return (
    <div className="flex flex-col gap-6">
      {isAdmin && <MasterPanel aliases={aliases} />}
      <ErpPanel erp={erp} isAdmin={isAdmin} />
      <MailboxPanel mailbox={mailbox} isAdmin={isAdmin} />
      <InboundPanel inbound={inbound} isAdmin={isAdmin} />
      <SlackPanel webhook={webhook} isAdmin={isAdmin} />
      <SsoPanel sso={ssoDomain} isAdmin={isAdmin} />
    </div>
  );
}
