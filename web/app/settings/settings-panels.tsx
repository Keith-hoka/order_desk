"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import {
  clearInboundTokenAction,
  rotateInboundTokenAction,
  saveSsoDomainAction,
  verifySsoDomainAction,
  saveMailboxAction,
  saveSlackWebhookAction,
} from "../actions";
import type {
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

export function SettingsPanels({
  mailbox,
  webhook,
  inbound,
  ssoDomain,
  isAdmin,
}: {
  mailbox: MailboxSetting;
  webhook: WebhookSetting;
  inbound: InboundTokenStatus;
  ssoDomain: SsoDomainStatus;
  isAdmin: boolean;
}) {
  return (
    <div className="flex flex-col gap-6">
      <MailboxPanel mailbox={mailbox} isAdmin={isAdmin} />
      <InboundPanel inbound={inbound} isAdmin={isAdmin} />
      <SlackPanel webhook={webhook} isAdmin={isAdmin} />
      <SsoPanel sso={ssoDomain} isAdmin={isAdmin} />
    </div>
  );
}
