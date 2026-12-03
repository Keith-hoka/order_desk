"use client";

import { useEffect, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import type { MessageKey, Translate } from "@/lib/i18n";
import { useT } from "./locale";
import {
  attachmentTableAction,
  deleteExceptionAction,
  extractInboxAction,
  listCustomersAction,
  listJobsAction,
  searchProductsAction,
  setPicksAction,
  submitReviewAction,
  retryJobAction,
} from "./actions";
import type {
  Check,
  CustomerOption,
  DocumentInfo,
  Extraction,
  FieldFlag,
  Fulfillment,
  Job,
  LineItem,
  MailboxSetting,
  ProductOption,
  ReviewItem,
  ReviewStatus,
} from "@/lib/types";

// mirrors LINE_DELETED in order_desk.flywheel.corrections: a whole-line edit
// with this value removes the line item the model invented
const LINE_DELETED = "__deleted__";

// what a routed-away item edits against: an empty order with one blank line,
// so a reviewer can rescue an order the router missed (mirrors the backend's
// empty_extraction; the backend grows lines from the edit paths)
const EMPTY_EXTRACTION: Extraction = {
  customer_po_text: null,
  requested_date_text: null,
  delivery_address_text: null,
  buyer_name_text: null,
  notes: null,
  line_items: [
    { product_text: "", quantity: null, unit_text: null, unit_price_text: null, item_notes: null },
  ],
};

// the 66 committed human-test emails (EXC-0000..EXC-0065) are the demo's
// substrate and cannot be deleted; live-extracted items (hex ids) can
const isSeedItem = (id: string) => /^EXC-\d{4}$/.test(id);

const BLANK_LINE: LineItem = {
  product_text: "",
  quantity: null,
  unit_text: null,
  unit_price_text: null,
  item_notes: null,
};

/** Rows to render: the extraction's lines plus any lines the edits created
 *  past the end (the backend appends those on apply). Only FIELD edits
 *  (line_items.N.something) create a row -- a stray deletion marker beyond
 *  the real lines is a no-op and must not conjure phantom rows. */
function lineRowCount(ex: Extraction, edits: Record<string, string>): number {
  let n = ex.line_items.length;
  for (const path of Object.keys(edits)) {
    const m = path.match(/^line_items\.(\d+)\./);
    if (m) n = Math.max(n, parseInt(m[1], 10) + 1);
  }
  return n;
}

type ReasonKind = "reply" | "band" | "violation";

/** "line 2 quantity" for line_items.1.quantity, in the reader's language. */
function fieldName(t: Translate, path: string | null): string {
  if (!path) return "";
  const m = path.match(/^line_items\.(\d+)(?:\.(.+))?$/);
  if (m) {
    const line = t("field.line", { n: parseInt(m[1], 10) + 1 });
    return m[2] ? `${line} ${t(`field.${m[2]}` as MessageKey)}` : line;
  }
  return t(`field.${path}` as MessageKey);
}

/** Ask for a message the model could not read to be read again. The queue
 *  picks the result up on its next refresh. */
function ReadAgain({ jobId }: { jobId: string }) {
  const [state, setState] = useState<"idle" | "queued" | string>("idle");
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  const t = useT();

  function run() {
    startTransition(async () => {
      const result = await retryJobAction(jobId);
      setState("error" in result ? result.error : "queued");
      router.refresh();
    });
  }

  return (
    <p className="mb-5 text-xs">
      <button
        onClick={run}
        disabled={pending || state === "queued"}
        className="rounded border border-line bg-surface px-3 py-1.5 text-ink-soft transition enabled:hover:border-ink-faint disabled:opacity-40"
      >
        {state === "queued" ? t("check.read_again_queued") : t("check.read_again")}
      </button>
      {state !== "idle" && state !== "queued" && <span className="ml-2 text-brick">{state}</span>}
    </p>
  );
}

/** A check in a reviewer's words. */
function checkText(t: Translate, c: Check): string {
  if (c.code === "required_missing" && c.path === "line_items") return t("check.no_lines");
  return t(`check.${c.code}` as MessageKey, { ...c.params, field: fieldName(t, c.path) });
}

const BLOCKING: Check["code"][] = [
  "extraction_failed",
  "required_missing",
  "multiple_orders",
  "sku_unresolved",
  "customer_unresolved",
];

function reasonFor(t: Translate, item: ReviewItem): { kind: ReasonKind; label: string } {
  if (item.checks.length > 0) {
    const first = item.checks.find((c) => BLOCKING.includes(c.code)) ?? item.checks[0];
    return {
      kind: BLOCKING.includes(first.code) ? "violation" : "reply",
      label: checkText(t, first),
    };
  }
  if (item.violations.length > 0) {
    return { kind: "violation", label: item.violations[0] };
  }
  if (item.asks.length > 0) {
    const isReply = item.asks[0].toLowerCase().includes("reply");
    return {
      kind: isReply ? "reply" : "violation",
      label: item.asks[0],
    };
  }
  const bandCount = item.field_flags.filter((f) => f.in_band).length;
  return {
    kind: "band",
    label: t("check.band", { n: bandCount }),
  };
}

const KIND_STYLE: Record<ReasonKind, { dot: string; bg: string; text: string }> = {
  reply: { dot: "bg-amber", bg: "bg-amber-bg", text: "text-amber" },
  band: { dot: "bg-ship", bg: "bg-ship-bg", text: "text-ship" },
  violation: { dot: "bg-brick", bg: "bg-brick-bg", text: "text-brick" },
};

export function ReviewQueue({
  items,
  mailbox,
  jobs,
}: {
  items: ReviewItem[];
  mailbox?: MailboxSetting;
  jobs: Job[];
}) {
  const t = useT();
  const [selectedId, setSelectedId] = useState<string | null>(
    items.length > 0 ? items[0].id : null
  );
  const [pending, startTransition] = useTransition();
  const [outcome, setOutcome] = useState<{
    id: string;
    action: ReviewStatus;
    fulfillment?: Fulfillment | null;
  } | null>(null);
  const router = useRouter();

  const selected = items.find((it) => it.id === selectedId) ?? null;

  function handleReview(action: ReviewStatus, edits: Record<string, string> = {}) {
    if (!selected) return;
    startTransition(async () => {
      const result = await submitReviewAction(selected.id, action, edits);
      if ("error" in result) {
        window.alert(result.error);
        return;
      }
      setOutcome({ id: result.item.id, action, fulfillment: result.item.fulfillment });
      router.refresh();
    });
  }

  function handleDelete(id: string) {
    if (!window.confirm(t("queue.delete_confirm", { id }))) return;
    startTransition(async () => {
      const result = await deleteExceptionAction(id);
      if ("error" in result) {
        window.alert(result.error);
        return;
      }
      if (selectedId === id) setSelectedId(null);
      router.refresh();
    });
  }

  // the panel stays even on an empty queue: it is how a new org gets its
  // first items
  if (items.length === 0) {
    return (
      <div>
        <ExtractPanel mailbox={mailbox} jobs={jobs} />
        <div className="grid place-items-center py-20 text-ink-faint">
          <p>{t("queue.empty")}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-[260px_minmax(0,1fr)] gap-8">
      <div className="col-span-2">
        <ExtractPanel mailbox={mailbox} jobs={jobs} />
      </div>
      <QueueList
        items={items}
        selectedId={selectedId}
        onSelect={setSelectedId}
        onDelete={handleDelete}
      />
      {selected ? (
        <div className={pending ? "opacity-60 transition-opacity" : ""}>
          <Detail
            item={selected}
            onReview={handleReview}
            outcome={outcome?.id === selected.id ? outcome : undefined}
          />
        </div>
      ) : (
        <div className="grid place-items-center text-ink-faint">
          <p>{t("queue.select")}</p>
        </div>
      )}
    </div>
  );
}

const JOBS_SHOWN = 5;
const POLL_MS = 2000;

const isActive = (job: Job) => job.status === "queued" || job.status === "running";

/** Changes whenever any job makes progress. */
const progressOf = (jobs: Job[]) => jobs.map((j) => `${j.id}:${j.status}:${j.attempts}`).join();

/** What a job did, or is doing, in a reviewer's words. */
function jobLine(t: Translate, job: Job): { text: string; tone: string } {
  const what = t(job.kind === "pull_mailbox" ? "job.pull" : "job.extraction");
  const error = job.error ?? "";
  if (job.status === "failed") return { text: t("job.failed", { what, error }), tone: "text-brick" };
  if (job.status === "running") return { text: t("job.running", { what }), tone: "text-ink-soft" };
  if (job.status === "queued") {
    return job.attempts > 0
      ? {
          text: t("job.retrying", { what, attempt: job.attempts + 1, max: job.max_attempts, error }),
          tone: "text-amber",
        }
      : { text: t("job.queued", { what }), tone: "text-ink-soft" };
  }
  if (job.kind === "pull_mailbox") {
    const r = job.result as { queued?: number; duplicates?: number } | null;
    return {
      text: t("job.pulled", { queued: r?.queued ?? 0, duplicates: r?.duplicates ?? 0 }),
      tone: "text-sage",
    };
  }
  return { text: t("job.extracted", { id: String(job.result?.item_id ?? "") }), tone: "text-sage" };
}

/** One click queues a pull of the org's mailbox and returns at once; the
 *  API's worker does the fetching and extracting. While any job is queued or
 *  running the jobs are polled every couple of seconds and the route is
 *  refreshed when one has moved, so progress and each new item appear as they
 *  land -- a refresh keeps client state, so a reviewer's unsaved edits
 *  survive it. */
function ExtractPanel({ mailbox, jobs }: { mailbox?: MailboxSetting; jobs: Job[] }) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  const active = jobs.filter(isActive).length;

  const shown = progressOf(jobs);

  useEffect(() => {
    if (active === 0) return;
    // ask for the jobs alone, and re-render the route only when that worked
    // and something moved: a poll that fails must not replace the page (and
    // with it a reviewer's unsaved edits) with an error
    const timer = setInterval(async () => {
      const result = await listJobsAction();
      if ("jobs" in result && progressOf(result.jobs) !== shown) router.refresh();
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [active, shown, router]);

  function run() {
    setError(null);
    startTransition(async () => {
      const result = await extractInboxAction("", "", "");
      if ("error" in result) setError(result.error);
    });
  }

  /** Files that never were an email -- a PDF from a portal, a photo of a
   *  note, a chat screenshot -- go in as one message and the same job. */
  function upload(files: FileList | null) {
    if (!files || files.length === 0) return;
    setError(null);
    const form = new FormData();
    for (const file of files) form.append("files", file);
    startTransition(async () => {
      const res = await fetch("/upload", { method: "POST", body: form });
      const result = await res.json();
      if (result.error) setError(result.error);
      router.refresh();
    });
  }

  return (
    <div className="mb-6 rounded-lg border border-line bg-surface px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <button
          onClick={run}
          disabled={pending || !mailbox?.configured}
          className="rounded-lg border border-line bg-surface px-4 py-2 text-sm text-ink transition enabled:hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("extract.button")}
        </button>
        <label
          className={`cursor-pointer rounded-lg border border-line bg-surface px-4 py-2 text-sm text-ink transition hover:border-ink-faint ${
            pending ? "pointer-events-none opacity-40" : ""
          }`}
        >
          {t("extract.upload")}
          <input
            type="file"
            multiple
            accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.xlsx,.csv,.txt"
            className="hidden"
            onChange={(e) => {
              upload(e.target.files);
              e.target.value = "";
            }}
          />
        </label>
        <span className="text-xs text-ink-faint">
          {active > 0 ? (
            t("extract.in_progress", { n: active })
          ) : mailbox?.configured ? (
            t("extract.pulls", { address: mailbox.address ?? "" })
          ) : (
            <>
              {t("extract.no_mailbox")}{" "}
              <a href="/settings" className="underline underline-offset-2 hover:text-ink-soft">
                {t("extract.set_one")}
              </a>
            </>
          )}
        </span>
        {error && <span className="text-xs text-brick">{error}</span>}
      </div>
      {jobs.length > 0 && (
        <ul className="mt-3 flex flex-col gap-1 border-t border-line-soft pt-3">
          {jobs.slice(0, JOBS_SHOWN).map((job) => {
            const line = jobLine(t, job);
            return (
              <li key={job.id} className="flex items-baseline gap-3 text-xs">
                <span className="font-mono text-ink-faint">
                  {new Date(job.created_at).toISOString().slice(11, 19)} UTC
                </span>
                <span className={line.tone}>{line.text}</span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function QueueList({
  items,
  selectedId,
  onSelect,
  onDelete,
}: {
  items: ReviewItem[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  const t = useT();
  return (
    <nav className="flex flex-col gap-1 border-r border-line pr-6">
      {items.map((item) => {
        const reason = reasonFor(t, item);
        const style = KIND_STYLE[reason.kind];
        const on = item.id === selectedId;
        const reviewed = item.status !== "pending";
        return (
          <div
            key={item.id}
            onClick={() => onSelect(item.id)}
            className={`group flex cursor-pointer flex-col gap-1.5 rounded-lg border px-2.5 py-2 text-left transition ${
              on
                ? "border-line bg-surface"
                : "border-transparent hover:bg-line-soft"
            }`}
          >
            <div className="flex items-center gap-2">
              <span className={`h-1.5 w-1.5 flex-none rounded-full ${style.dot}`} />
              <span className="font-mono text-xs text-ink">{item.id}</span>
              {reviewed && (
                <span className="font-mono text-[10px] uppercase text-sage">
                  {t(`status.${item.status}_short` as MessageKey)}
                </span>
              )}
              <span className="ml-auto font-mono text-[11px] text-ink-faint">
                {item.priority.toFixed(1)}
              </span>
              {/* fixed-width slot on every row so the priority column stays
                  aligned whether or not a delete button exists */}
              <span className="flex w-5 flex-none justify-end">
                {!isSeedItem(item.id) && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      onDelete(item.id);
                    }}
                    title={t("queue.delete")}
                    className="rounded px-1 text-xs text-ink-faint opacity-0 transition hover:bg-brick-bg hover:text-brick group-hover:opacity-100"
                  >
                    ✕
                  </button>
                )}
              </span>
            </div>
            <span className="truncate text-xs text-ink-soft">{item.subject}</span>
          </div>
        );
      })}
    </nav>
  );
}

const sizeText = (bytes: number) =>
  bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} kB`;

/** The message's attachments, each opened beside the fields: a PDF in the
 *  browser's viewer, an image as an image, a spreadsheet as a table. They are
 *  untrusted files -- served through /attachments, typed from their bytes,
 *  and never rendered as a page. One that was not read says why. */
function Documents({ item }: { item: ReviewItem }) {
  const t = useT();
  const [open, setOpen] = useState<number | null>(
    item.documents.find((d) => d.status !== "unread")?.index ?? null
  );
  const doc = item.documents.find((d) => d.index === open);
  return (
    <div className="mb-6">
      <p className="mb-1 text-[11px] uppercase tracking-wide text-ink-faint">
        {t("detail.attachments")}
      </p>
      <ul className="mb-2 flex flex-col gap-1">
        {item.documents.map((d) => (
          <li key={d.index} className="flex items-baseline gap-2 text-xs">
            <button
              onClick={() => setOpen(open === d.index ? null : d.index)}
              className={`font-mono underline underline-offset-2 ${
                open === d.index ? "text-ink" : "text-ink-soft hover:text-ink"
              }`}
            >
              {d.filename}
            </button>
            <span className="text-ink-faint">{sizeText(d.size)}</span>
            {d.status !== "read" && (
              <span className={d.status === "unread" ? "text-brick" : "text-amber"}>
                {t(d.status === "unread" ? "detail.not_read" : "detail.partly_read")}: {d.reason}
              </span>
            )}
          </li>
        ))}
      </ul>
      {doc && <DocumentView itemId={item.id} doc={doc} />}
    </div>
  );
}

function DocumentView({ itemId, doc }: { itemId: string; doc: DocumentInfo }) {
  const t = useT();
  const src = `/attachments/${encodeURIComponent(itemId)}/${doc.index}`;
  if (doc.media_type === "application/pdf") {
    return (
      <iframe
        src={src}
        title={doc.filename}
        className="h-[32rem] w-full rounded-lg border border-line bg-surface"
      />
    );
  }
  if (doc.media_type.startsWith("image/")) {
    return (
      // eslint-disable-next-line @next/next/no-img-element -- an untrusted, per-session file
      <img src={src} alt={doc.filename} className="max-h-[32rem] rounded-lg border border-line" />
    );
  }
  if (doc.media_type === "text/csv" || doc.media_type.includes("spreadsheetml")) {
    return <DocumentTable key={src} itemId={itemId} index={doc.index} />;
  }
  return (
    <a href={src} className="text-xs text-ink-soft underline underline-offset-2">
      {t("detail.download", { name: doc.filename })}
    </a>
  );
}

function DocumentTable({ itemId, index }: { itemId: string; index: number }) {
  const t = useT();
  const [rows, setRows] = useState<string[][] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    attachmentTableAction(itemId, index).then((result) => {
      if (!live) return;
      if ("error" in result) setError(result.error);
      else setRows(result.rows);
    });
    return () => {
      live = false;
    };
  }, [itemId, index]);

  if (error) return <p className="text-xs text-brick">{error}</p>;
  if (!rows) return <p className="text-xs text-ink-faint">{t("detail.loading")}</p>;
  return (
    <div className="max-h-[32rem] overflow-auto rounded-lg border border-line">
      <table className="w-full border-collapse text-xs">
        <tbody>
          {rows.map((row, r) => (
            <tr key={r} className="border-b border-line-soft">
              {row.map((cell, c) => (
                <td key={c} className="px-2 py-1 text-ink-soft">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Who ordered and which of the org's products each line means, with a
 *  picker for each. A pick is saved at once, shown as the match, used when
 *  the order is sent, and remembered for the next order from this customer. */
function Matching({ item }: { item: ReviewItem }) {
  const t = useT();
  const [pending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);
  const [customers, setCustomers] = useState<CustomerOption[] | null>(null);
  const router = useRouter();
  const resolution = item.resolution!;

  useEffect(() => {
    let live = true;
    listCustomersAction().then((list) => live && setCustomers(list));
    return () => {
      live = false;
    };
  }, []);

  function pick(change: { customer?: string; line?: [number, string] }) {
    setError(null);
    const lines = { ...(item.picks.lines ?? {}) };
    if (change.line) lines[String(change.line[0])] = change.line[1];
    const picks = { customer: change.customer ?? item.picks.customer ?? null, lines };
    startTransition(async () => {
      const result = await setPicksAction(item.id, picks);
      if ("error" in result) setError(result.error);
      router.refresh();
    });
  }

  return (
    <div className={`mt-5 rounded-lg border border-line p-3 ${pending ? "opacity-60" : ""}`}>
      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        {t("match.title")}
      </p>
      <div className="mb-2 flex flex-wrap items-baseline gap-2 text-xs">
        <span className="w-16 text-ink-faint">{t("match.customer")}</span>
        {resolution.customer ? (
          <span className="text-ink">
            {resolution.customer.name}{" "}
            <span className="font-mono text-ink-faint">{resolution.customer.code}</span>
            <span className="ml-2 text-ink-faint">
              {t(`method.${resolution.customer.method}` as MessageKey)}
            </span>
          </span>
        ) : (
          <span className="text-brick">
            {t("match.not_recognised")}
            {item.sender ? ` (${item.sender})` : ""}
          </span>
        )}
        <select
          value=""
          onChange={(e) => e.target.value && pick({ customer: e.target.value })}
          className="rounded border border-line bg-surface px-1.5 py-1 text-xs text-ink-soft"
        >
          <option value="">
            {t(resolution.customer ? "match.change" : "match.pick_customer")}
          </option>
          {(customers ?? []).map((c) => (
            <option key={c.code} value={c.code}>
              {c.name} ({c.code})
            </option>
          ))}
        </select>
      </div>
      {resolution.lines.map((line, i) => (
        <div key={i} className="flex flex-wrap items-baseline gap-2 border-t border-line-soft py-1.5 text-xs">
          <span className="w-16 text-ink-faint">{t("match.line", { n: i + 1 })}</span>
          {line.sku ? (
            <span className="text-ink">
              <span className="font-mono">{line.sku}</span> {line.name}
              <span className={`ml-2 ${line.method === "fuzzy" || line.method === "history" ? "text-amber" : "text-ink-faint"}`}>
                {t(`method.${line.method}` as MessageKey)}
              </span>
            </span>
          ) : (
            <span className="text-brick">{t("match.no_match")}</span>
          )}
          <ProductPicker
            candidates={line.candidates}
            label={t(line.sku ? "match.change" : "match.pick_product")}
            onPick={(sku) => pick({ line: [i, sku] })}
          />
        </div>
      ))}
      {error && <p className="mt-2 text-xs text-brick">{error}</p>}
    </div>
  );
}

/** Type to search the org's products by code or name; the closest matches
 *  are offered before anything is typed. */
function ProductPicker({
  candidates,
  label,
  onPick,
}: {
  candidates: ProductOption[];
  label: string;
  onPick: (sku: string) => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<ProductOption[] | null>(null);

  useEffect(() => {
    if (!open || query.trim() === "") return;
    let live = true;
    const timer = setTimeout(() => {
      searchProductsAction(query).then((options) => live && setFound(options));
    }, 200);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [open, query]);

  if (!open) {
    return (
      <button
        onClick={() => setOpen(true)}
        className="rounded border border-line px-1.5 py-0.5 text-xs text-ink-soft hover:border-ink-faint"
      >
        {label}
      </button>
    );
  }
  const options = query.trim() === "" ? candidates : (found ?? []);
  return (
    <div className="w-full">
      <input
        autoFocus
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={t("match.search")}
        className="mb-1 w-full rounded border border-line px-2 py-1 text-xs text-ink outline-none focus:border-ship"
      />
      <ul className="max-h-40 overflow-auto rounded border border-line-soft">
        {options.map((option) => (
          <li key={option.sku}>
            <button
              onClick={() => {
                setOpen(false);
                onPick(option.sku);
              }}
              className="flex w-full gap-2 px-2 py-1 text-left text-xs hover:bg-line-soft"
            >
              <span className="font-mono text-ink">{option.sku}</span>
              <span className="text-ink-soft">{option.name}</span>
            </button>
          </li>
        ))}
        {options.length === 0 && (
          <li className="px-2 py-1 text-xs text-ink-faint">{t("match.nothing")}</li>
        )}
      </ul>
      <button onClick={() => setOpen(false)} className="mt-1 text-[11px] text-ink-faint underline">
        {t("match.cancel")}
      </button>
    </div>
  );
}

function sameEdits(a: Record<string, string>, b: Record<string, string>): boolean {
  const ka = Object.keys(a);
  return ka.length === Object.keys(b).length && ka.every((k) => a[k] === b[k]);
}

/** Required-field gaps in the extraction after the reviewer's corrections.
 *  An approve claims the order is complete; the backend enforces the same
 *  rule with a 422. */
/** What stops an approve, in words. The server decides (it knows the org's
 *  rules and master); the screen only names it. */
function missingRequiredFields(t: Translate, item: ReviewItem): string[] {
  return item.blockers.map((path) =>
    path === "line_items" ? t("field.at_least_one_line") : fieldName(t, path)
  );
}

const samePicks = (a: object, b: object) => JSON.stringify(a) === JSON.stringify(b);

/** Approve sends (or amends) an order; it greys out once the current
 *  corrections are in the ERP, and re-arms when the fields change again. */
function approveDisabled(item: ReviewItem): boolean {
  if (item.status === "pending" || item.status === "rejected") return false;
  const f = item.fulfillment;
  // approved as-is with nothing ever sent (e.g. no sink configured): done.
  // edited with nothing sent yet: the corrections still await an approve.
  if (!f) return item.status === "approved";
  if (!f.submitted) return false; // held or errored -- approve retries
  // the store stamps for_edits on legacy records at load, so this compares
  // what was sent against what the reviewer has corrected since
  return sameEdits(f.for_edits ?? {}, item.edits) && samePicks(f.for_picks ?? {}, item.picks);
}

function Detail({
  item,
  onReview,
  outcome,
}: {
  item: ReviewItem;
  onReview: (action: ReviewStatus, edits?: Record<string, string>) => void;
  outcome?: { action: ReviewStatus; fulfillment?: Fulfillment | null };
}) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  // only paths the reviewer actually changed; an unchanged field must never
  // reach the flywheel as a "correction"
  const [draft, setDraft] = useState<Record<string, string>>({});
  // rows shown in edit mode; "Add line" extends it past the extraction's lines
  const [editLineCount, setEditLineCount] = useState(0);

  const reason = reasonFor(t, item);
  const style = KIND_STYLE[reason.kind];
  // a routed-away item shows its "no extraction" note until the reviewer acts;
  // in edit mode (or once corrections exist) it edits against the skeleton
  const ex =
    item.extraction ??
    (editing || Object.keys(item.edits).length > 0 ? EMPTY_EXTRACTION : null);
  const flagMap = new Map(item.field_flags.map((f) => [f.path, f]));
  const missing = missingRequiredFields(t, item);

  function stage(path: string, original: string, next: string) {
    setDraft((prev) => {
      const copy = { ...prev };
      if (next === original) delete copy[path];
      else copy[path] = next;
      return copy;
    });
  }

  function startEditing() {
    // seed with saved corrections: the backend replaces edits wholesale on each
    // submit, so starting from {} would silently drop prior corrections. Drop
    // phantom deletions (markers for lines the extraction never had -- an
    // earlier UI staged those for added-then-removed rows); they are no-ops.
    const realLines = (item.extraction ?? EMPTY_EXTRACTION).line_items.length;
    const seeded: Record<string, string> = {};
    for (const [path, value] of Object.entries(item.edits)) {
      const m = path.match(/^line_items\.(\d+)$/);
      if (m && value === LINE_DELETED && parseInt(m[1], 10) >= realLines) continue;
      seeded[path] = value;
    }
    setDraft(seeded);
    // at least one line row: an extraction with zero lines would otherwise
    // hide the whole section -- Add line included -- leaving the order
    // unapprovable with no way to fix it
    setEditLineCount(
      Math.max(1, lineRowCount(item.extraction ?? EMPTY_EXTRACTION, seeded))
    );
    setEditing(true);
  }

  function stageLineDelete(i: number, deleted: boolean) {
    setDraft((prev) => {
      const copy = { ...prev };
      if (deleted) copy[`line_items.${i}`] = LINE_DELETED;
      else delete copy[`line_items.${i}`];
      return copy;
    });
  }

  /** A UI-added row never existed in the extraction: removing it collapses the
   *  row outright (dropping its staged edits, shifting later added rows down)
   *  rather than staging a LINE_DELETED marker meant for real lines. */
  function removeAddedLine(i: number) {
    setDraft((prev) => {
      const next: Record<string, string> = {};
      for (const [path, value] of Object.entries(prev)) {
        const m = path.match(/^line_items\.(\d+)(\..+)?$/);
        if (m) {
          const idx = parseInt(m[1], 10);
          if (idx === i) continue;
          if (idx > i) {
            next[`line_items.${idx - 1}${m[2] ?? ""}`] = value;
            continue;
          }
        }
        next[path] = value;
      }
      return next;
    });
    setEditLineCount((c) => Math.max(1, c - 1));
  }

  function save() {
    const edits = draft;
    setEditing(false);
    setDraft({});
    // two-step flow: saving records corrections only; Approve is the send.
    // nothing new over what is already saved -- just leave edit mode
    if (sameEdits(edits, item.edits)) return;
    onReview("edited", edits);
  }

  function cancel() {
    setEditing(false);
    setDraft({});
  }

  return (
    <section className="pl-1">
      <div className="mb-1 flex items-center gap-2">
        <span className="font-mono text-xs text-ink-faint">{item.id}</span>
        <span className="ml-auto text-xs text-ink-faint">
          {t("detail.priority", { n: item.priority.toFixed(1) })}
        </span>
      </div>
      <h2 className="mb-4 text-lg font-medium leading-snug text-ink">{item.subject}</h2>

      <div className={`mb-5 flex items-start gap-2.5 rounded-lg px-3 py-2.5 ${style.bg}`}>
        <span className={`mt-1.5 h-1.5 w-1.5 flex-none rounded-full ${style.dot}`} />
        <span className={`text-sm leading-relaxed ${style.text}`}>{reason.label}</span>
      </div>

      {item.checks
        .filter((c) => c.code === "extraction_failed")
        .map((c) => (
          <ReadAgain key={String(c.params.job_id)} jobId={String(c.params.job_id)} />
        ))}

      {item.checks.length > 1 && (
        <ul className="mb-5 flex flex-col gap-1 text-xs text-ink-soft">
          {item.checks.map((c, i) => (
            <li key={i}>· {checkText(t, c)}</li>
          ))}
        </ul>
      )}

      <p className="mb-1 text-[11px] uppercase tracking-wide text-ink-faint">{t("detail.email")}</p>
      <p className="mb-6 whitespace-pre-wrap rounded-lg bg-surface px-3 py-2.5 text-sm leading-relaxed text-ink-soft">
        {item.body || t("detail.no_text")}
      </p>

      {item.documents.length > 0 && <Documents key={`documents-${item.id}`} item={item} />}

      <p className="mb-2 text-[11px] uppercase tracking-wide text-ink-faint">
        {t("detail.extracted")}
      </p>
      {ex ? (
        <>
          <table className="mb-3 w-full border-collapse">
            <tbody>
              <FieldRow
                label={t("label.po")}
                path="customer_po_text"
                value={ex.customer_po_text}
                edit={item.edits["customer_po_text"]}
                flag={flagMap.get("customer_po_text")}
                editing={editing}
                onStage={stage}
              />
              <FieldRow
                label={t("label.address")}
                path="delivery_address_text"
                value={ex.delivery_address_text}
                edit={item.edits["delivery_address_text"]}
                flag={flagMap.get("delivery_address_text")}
                editing={editing}
                onStage={stage}
              />
              <FieldRow
                label={t("label.buyer")}
                path="buyer_name_text"
                value={ex.buyer_name_text}
                edit={item.edits["buyer_name_text"]}
                flag={flagMap.get("buyer_name_text")}
                editing={editing}
                onStage={stage}
              />
              <FieldRow
                label={t("label.date")}
                path="requested_date_text"
                value={ex.requested_date_text}
                edit={item.edits["requested_date_text"]}
                flag={flagMap.get("requested_date_text")}
                editing={editing}
                onStage={stage}
              />
            </tbody>
          </table>
          {(editing ? editLineCount : lineRowCount(ex, item.edits)) > 0 && (
            <>
              <p className="mb-1 mt-4 text-[11px] text-ink-faint">{t("detail.lines")}</p>
              {Array.from(
                { length: editing ? editLineCount : lineRowCount(ex, item.edits) },
                (_, i) => {
                // a deletion marker for a line the extraction never had is a
                // leftover no-op from an added-then-removed row; show nothing
                if (
                  i >= ex.line_items.length &&
                  item.edits[`line_items.${i}`] === LINE_DELETED
                ) {
                  return null;
                }
                const li = ex.line_items[i] ?? BLANK_LINE;
                const pf = flagMap.get(`line_items.${i}.product_text`);
                const productEdit = item.edits[`line_items.${i}.product_text`];
                const qtyEdit = item.edits[`line_items.${i}.quantity`];
                const product = productEdit ?? li.product_text;
                const qtyShown = qtyEdit ?? (li.quantity !== null ? String(li.quantity) : null);
                const qty =
                  qtyShown !== null ? `${qtyShown} ${li.unit_text ?? ""}`.trim() : null;
                const deletedDraft = draft[`line_items.${i}`] === LINE_DELETED;
                const deletedSaved = item.edits[`line_items.${i}`] === LINE_DELETED;
                return (
                  <div
                    key={i}
                    className="flex items-baseline justify-between gap-3 border-b border-line py-2"
                  >
                    {editing ? (
                      deletedDraft ? (
                        <>
                          <span className="flex-1 text-sm text-ink-faint line-through">
                            {product}
                          </span>
                          <LineButton
                            label={t("edit.restore")}
                            onClick={() => stageLineDelete(i, false)}
                          />
                        </>
                      ) : (
                        <>
                          <input
                            defaultValue={product}
                            placeholder={t("edit.item_placeholder")}
                            title="Line item name"
                            onChange={(e) =>
                              stage(
                                `line_items.${i}.product_text`,
                                li.product_text,
                                e.target.value
                              )
                            }
                            className="min-w-0 flex-1 rounded border border-line px-2 py-1 text-sm text-ink outline-none focus:border-ship"
                          />
                          <input
                            defaultValue={qtyShown ?? ""}
                            placeholder={t("edit.qty")}
                            title="Quantity"
                            inputMode="numeric"
                            onChange={(e) =>
                              stage(
                                `line_items.${i}.quantity`,
                                String(li.quantity ?? ""),
                                e.target.value
                              )
                            }
                            className="w-20 rounded border border-line px-2 py-1 text-right font-mono text-xs text-ink outline-none focus:border-ship"
                          />
                          <LineButton
                            label={t("edit.remove")}
                            onClick={() =>
                              i < ex.line_items.length
                                ? stageLineDelete(i, true)
                                : removeAddedLine(i)
                            }
                          />
                        </>
                      )
                    ) : deletedSaved ? (
                      <>
                        <span className="text-sm text-ink-faint line-through">
                          {li.product_text}
                        </span>
                        <RemovedBadge />
                      </>
                    ) : (
                      <>
                        <span className="text-sm text-ink">
                          {product}
                          {productEdit !== undefined && <EditedBadge />}
                          {pf?.in_band && <ConfBadge value={pf.raw_confidence} />}
                        </span>
                        <span className="font-mono text-xs text-ink-soft">
                          {qty ?? <span className="italic text-ink-faint">{t("detail.qty_not_found")}</span>}
                          {qtyEdit !== undefined && <EditedBadge />}
                        </span>
                      </>
                    )}
                  </div>
                );
                }
              )}
              {editing && (
                <div className="mt-2">
                  <LineButton
                    label={t("edit.add_line")}
                    onClick={() => setEditLineCount((c) => c + 1)}
                  />
                </div>
              )}
            </>
          )}
        </>
      ) : (
        <p className="text-sm italic text-ink-faint">
          {t("detail.no_extraction")}
        </p>
      )}

      <div className="mt-6 flex items-center gap-2">
        {editing ? (
          <>
            <ActionButton onClick={save} label={t("edit.save")} />
            <ActionButton onClick={cancel} label={t("edit.cancel")} />
            <span className="ml-1 text-xs text-ink-faint">
              {sameEdits(draft, item.edits)
                ? t("edit.no_changes")
                : t("edit.changed", { n: Object.keys(draft).length })}
            </span>
          </>
        ) : (
          <>
            <ActionButton
              onClick={() => onReview("approved")}
              label={t("action.approve")}
              disabled={approveDisabled(item) || missing.length > 0}
            />
            <ActionButton onClick={startEditing} label={t("action.edit")} />
            <ActionButton onClick={() => onReview("rejected")} label={t("action.reject")} />
          </>
        )}
      </div>
      {!editing && item.resolution && <Matching key={`matching-${item.id}`} item={item} />}
      {!editing && missing.length > 0 && !approveDisabled(item) && (
        <p className="mt-2 text-xs text-brick">
          {t("approve.needs", { missing: missing.join(", ") })}
        </p>
      )}

      {/* a fresh submission reports exactly what the backend just did; otherwise
          fall back to the recorded fulfilment, which survives a refresh */}
      {outcome?.action === "edited" && (
        <p className="mt-3 text-xs text-ink-faint">
          {t("status.saved")}
        </p>
      )}
      {outcome?.action === "approved" && <Outcome fulfillment={outcome.fulfillment} />}
      {outcome === undefined && item.fulfillment != null && (
        <Outcome fulfillment={item.fulfillment} />
      )}
      {outcome === undefined && item.status !== "pending" && (
        <p className="mt-3 text-xs text-ink-faint">
          {item.status === "approved" &&
            (Object.keys(item.edits).length > 0
              ? t("status.approved_edits", { n: Object.keys(item.edits).length })
              : t("status.approved"))}
          {item.status === "rejected" && t("status.rejected")}
          {item.status === "edited" && t("status.edited", { n: Object.keys(item.edits).length })}
        </p>
      )}
    </section>
  );
}

/** Report what the backend actually did, rather than asserting an outcome. */
function Outcome({ fulfillment }: { fulfillment?: Fulfillment | null }) {
  const t = useT();
  if (!fulfillment) {
    return (
      <p className="mt-3 text-xs text-ink-faint">
        {t("outcome.no_sink")}
      </p>
    );
  }
  if (fulfillment.submitted) {
    return (
      <p className="mt-3 text-xs text-sage">
        {fulfillment.amends
          ? t("outcome.amended", { id: fulfillment.order_id ?? "", amends: fulfillment.amends })
          : t("outcome.sent", { id: fulfillment.order_id ?? "" })}
        {fulfillment.by && <> · {t("outcome.by", { who: fulfillment.by })}</>}
        {fulfillment.notify_error && (
          <span className="text-brick">
            {" — "}
            {fulfillment.notify_error === "no notification channel configured"
              ? t("outcome.no_channel")
              : t("outcome.notify_failed", { error: fulfillment.notify_error })}
          </span>
        )}
      </p>
    );
  }
  const blockers = [
    ...(fulfillment.unresolved.length > 0
      ? [`unresolved: ${fulfillment.unresolved.join(", ")}`]
      : []),
    ...(fulfillment.issues ?? []),
  ];
  return (
    <p className="mt-3 text-xs text-brick">
      Held — {fulfillment.reason}
      {blockers.length > 0 && <> ({blockers.join("; ")})</>}
    </p>
  );
}

function FieldRow({
  label,
  path,
  value,
  edit,
  flag,
  editing,
  onStage,
}: {
  label: string;
  path: string;
  value: string | null;
  edit?: string;
  flag?: FieldFlag;
  editing: boolean;
  onStage: (path: string, original: string, next: string) => void;
}) {
  const t = useT();
  const shown = edit ?? value;
  return (
    <tr className="border-b border-line">
      <td className="w-40 py-2 align-top text-xs text-ink-faint">{label}</td>
      <td className="py-2 text-sm text-ink">
        {editing ? (
          <input
            defaultValue={shown ?? ""}
            onChange={(e) => onStage(path, value ?? "", e.target.value)}
            className="w-full rounded border border-line px-2 py-1 text-sm text-ink outline-none focus:border-ship"
          />
        ) : (
          <>
            {shown ?? <span className="italic text-ink-faint">{t("detail.not_found")}</span>}
            {edit !== undefined && <EditedBadge />}
            {flag?.in_band && <ConfBadge value={flag.raw_confidence} />}
          </>
        )}
      </td>
    </tr>
  );
}

function EditedBadge() {
  return (
    <span className="ml-2 rounded bg-sage-bg px-1.5 py-0.5 font-mono text-[11px] text-sage">
      corrected
    </span>
  );
}

function RemovedBadge() {
  return (
    <span className="rounded bg-brick-bg px-1.5 py-0.5 font-mono text-[11px] text-brick">
      removed
    </span>
  );
}

function LineButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="rounded border border-line px-2 py-1 text-xs text-ink-soft transition hover:border-ink-faint"
    >
      {label}
    </button>
  );
}

function ConfBadge({ value }: { value: number }) {
  return (
    <span className="ml-2 rounded bg-ship-bg px-1.5 py-0.5 font-mono text-[11px] text-ship">
      {value.toFixed(2)}
    </span>
  );
}

function ActionButton({
  onClick,
  label,
  disabled = false,
}: {
  onClick: () => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className="flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink transition enabled:hover:border-ink-faint enabled:active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
    >
      {label}
    </button>
  );
}
