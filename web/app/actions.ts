"use server";

import { revalidatePath } from "next/cache";
import {
  clearInboundToken,
  createExportBatch,
  deleteAlias,
  deleteException,
  extractEmail,
  extractInbox,
  fetchAttachmentTable,
  fetchJobs,
  listCustomers,
  retryJob,
  rotateInboundToken,
  searchProducts,
  sendOrder,
  setErp,
  setPicks,
  setSsoDomain,
  verifySsoDomain,
  setMailbox,
  setSlackWebhook,
  submitReview,
  syncErp,
  testErp,
} from "@/lib/api-server";
import type {
  CustomerOption,
  Job,
  MailboxSetting,
  Picks,
  ProductOption,
  ReviewItem,
  ReviewStatus,
  WebhookSetting,
} from "@/lib/types";

/** Store the org's mailbox (admin only); the queue's Extract pulls from it. */
export async function saveMailboxAction(
  host: string,
  address: string,
  password: string
): Promise<{ setting: MailboxSetting } | { error: string }> {
  try {
    const setting = await setMailbox(host, address, password);
    revalidatePath("/");
    revalidatePath("/settings");
    return { setting };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Create or replace the org's inbound webhook URL (admin only). The URL is
 *  returned to this one caller and never stored in a readable form. */
export async function rotateInboundTokenAction(): Promise<{ url: string } | { error: string }> {
  try {
    const { url } = await rotateInboundToken();
    revalidatePath("/settings");
    return { url };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Claim (or, with "", release) the org's single-sign-on email domain. */
export async function saveSsoDomainAction(domain: string): Promise<{ ok: true } | { error: string }> {
  try {
    await setSsoDomain(domain);
    revalidatePath("/settings");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Check the claim's DNS record; the claim takes effect when it is found. */
export async function verifySsoDomainAction(): Promise<{ ok: true } | { error: string }> {
  try {
    await verifySsoDomain();
    revalidatePath("/settings");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Turn the org's inbound webhook off (admin only). */
export async function clearInboundTokenAction(): Promise<{ ok: true } | { error: string }> {
  try {
    await clearInboundToken();
    revalidatePath("/settings");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Store the org's Slack webhook (admin only); fulfilment notifies it. */
export async function saveSlackWebhookAction(
  url: string
): Promise<{ setting: WebhookSetting } | { error: string }> {
  try {
    const setting = await setSlackWebhook(url);
    revalidatePath("/");
    return { setting };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * Queue a pull of the org's mailbox. Returns at once with the queued jobs:
 * the API's worker fetches the unseen emails and runs each through the live
 * pipeline, and the queue page shows them as they land.
 */
export async function extractInboxAction(
  address: string,
  host: string,
  password: string
): Promise<{ jobs: Job[] } | { error: string }> {
  try {
    const jobs = await extractInbox(address, host, password);
    revalidatePath("/");
    return { jobs };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** The org's jobs for the progress poll. A failure is a value, not a throw:
 *  a poll that cannot reach the API must leave the page as it is. */
export async function listJobsAction(): Promise<{ jobs: Job[] } | { error: string }> {
  try {
    return { jobs: await fetchJobs() };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** A spreadsheet attachment's cells, for the review screen to draw. */
export async function attachmentTableAction(
  id: string,
  index: number
): Promise<{ rows: string[][] } | { error: string }> {
  try {
    return { rows: await fetchAttachmentTable(id, index) };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Remove a live-extracted item; the backend refuses on the committed seed. */
export async function deleteExceptionAction(
  id: string
): Promise<{ ok: true } | { error: string }> {
  try {
    await deleteException(id);
    revalidatePath("/");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Queue one pasted email for the live pipeline. */
export async function extractEmailAction(
  subject: string,
  body: string
): Promise<{ job: Job } | { error: string }> {
  try {
    const job = await extractEmail(subject, body);
    revalidatePath("/");
    return { job };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * Submit a review decision and return what the backend did with it.
 *
 * The result carries the fulfilment outcome, so the UI can report whether the
 * order reached the ERP, was held on an unresolved SKU, or went nowhere because
 * no sink is configured -- rather than asserting an outcome it never observed.
 *
 * Runs on the server: the session's org scope is minted into the API token, so
 * a user can only act on their own org's items (the backend 404s on anything
 * else).
 */
export async function submitReviewAction(
  id: string,
  action: ReviewStatus,
  edits: Record<string, string> = {}
): Promise<{ item: ReviewItem } | { error: string }> {
  // a rejected submission (e.g. the backend's 422 required-field check) is an
  // outcome to show, not an exception to crash the page with
  try {
    const item = await submitReview(id, action, edits);
    revalidatePath("/");
    return { item };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Save the reviewer's choice of customer and SKUs for an item. */
export async function setPicksAction(
  id: string,
  picks: Picks
): Promise<{ item: ReviewItem } | { error: string }> {
  try {
    const item = await setPicks(id, picks);
    revalidatePath("/");
    return { item };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** The picker's search over the org's products. */
export async function searchProductsAction(query: string): Promise<ProductOption[]> {
  try {
    return await searchProducts(query);
  } catch {
    return [];
  }
}

export async function listCustomersAction(): Promise<CustomerOption[]> {
  try {
    return await listCustomers();
  } catch {
    return [];
  }
}

/** Forget a learned alias (admin only). */
export async function deleteAliasAction(
  mention: string,
  customerCode: string | null
): Promise<{ ok: true } | { error: string }> {
  try {
    await deleteAlias(mention, customerCode);
    revalidatePath("/settings");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Export every waiting order as one batch (admin only). */
export async function createExportBatchAction(
  profile: string
): Promise<{ id: string } | { error: string }> {
  try {
    const batch = await createExportBatch(profile);
    revalidatePath("/export");
    return { id: batch.id };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Connect the org to its own order system, or disconnect it (all empty). Admin only. */
export async function saveErpAction(
  kind: string,
  account: string,
  key: string
): Promise<{ ok: true } | { error: string }> {
  try {
    await setErp(kind, account, key);
    revalidatePath("/settings");
    revalidatePath("/export");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Ask the connected system whether it accepts the stored id and key. */
export async function testErpAction(): Promise<{ ok: boolean; detail: string }> {
  try {
    return await testErp();
  } catch (e) {
    return { ok: false, detail: e instanceof Error ? e.message : String(e) };
  }
}

/** Queue bringing in the connected system's products and customers. */
export async function syncErpAction(): Promise<{ ok: true } | { error: string }> {
  try {
    await syncErp();
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Queue writing one waiting order into the connected system again. */
export async function sendOrderAction(orderId: string): Promise<{ ok: true } | { error: string }> {
  try {
    await sendOrder(orderId);
    revalidatePath("/export");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** Read again a message the model could not read the first time. */
export async function retryJobAction(jobId: string): Promise<{ ok: true } | { error: string }> {
  try {
    await retryJob(jobId);
    revalidatePath("/");
    return { ok: true };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}
