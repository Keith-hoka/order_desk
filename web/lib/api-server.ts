/**
 * Server-side review API client (Phase 11, block B).
 *
 * Every call runs on the Next.js server: it reads the session, mints an API
 * token carrying the user's org scope, and calls FastAPI. The backend then
 * filters the review queue by that org (Phase 11 block A), so a user only ever
 * sees their own org's exceptions.
 */
import "server-only";
import { auth } from "@/auth";
import { mintApiToken } from "./api-token";
import type {
  AliasInfo,
  AuditEvent,
  CustomerOption,
  ErpConnection,
  ExportBatch,
  ExportState,
  ImportResult,
  InboundTokenCreated,
  InboundTokenStatus,
  Job,
  MailboxSetting,
  Picks,
  ProductOption,
  QualityWeek,
  ReviewItem,
  ReviewStatus,
  Role,
  SsoDomainStatus,
  User,
  WebhookSetting,
} from "./types";

const API_BASE = process.env.API_BASE ?? "http://localhost:8000";

/** The API's own explanation of a refusal, when it gave one. */
async function refusal(res: Response, fallback: string): Promise<Error> {
  const detail = await res
    .json()
    .then((d) => d.detail)
    .catch(() => null);
  return new Error(typeof detail === "string" ? detail : `${fallback} (${res.status})`);
}

async function authHeaders(): Promise<HeadersInit> {
  const session = await auth();
  const user = session?.user as
    | { email?: string | null; orgId?: string; role?: "admin" | "reviewer" }
    | undefined;
  if (!user?.email || !user.orgId || !user.role) {
    throw new Error("not authenticated");
  }
  const token = await mintApiToken({
    email: user.email,
    orgId: user.orgId,
    role: user.role,
  });
  return { "Content-Type": "application/json", Authorization: `Bearer ${token}` };
}

export async function fetchExceptions(): Promise<ReviewItem[]> {
  const res = await fetch(`${API_BASE}/exceptions`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Failed to load queue (${res.status})`);
  return res.json();
}

interface ApiUser {
  email: string;
  org_id: string;
  role: Role;
}

function toUser(u: ApiUser): User {
  return { email: u.email, orgId: u.org_id, role: u.role };
}

/** Members of the signed-in admin's org; the API takes the org from the token. */
export async function listMembers(): Promise<User[]> {
  const res = await fetch(`${API_BASE}/org/members`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw await refusal(res, "Failed to load members");
  return ((await res.json()) as ApiUser[]).map(toUser);
}

export async function addMember(email: string, password: string): Promise<User> {
  const res = await fetch(`${API_BASE}/org/members`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) throw await refusal(res, "Failed to add member");
  return toUser(await res.json());
}

export async function removeMember(email: string): Promise<void> {
  const res = await fetch(`${API_BASE}/org/members/${encodeURIComponent(email)}`, {
    method: "DELETE",
    headers: await authHeaders(),
  });
  if (!res.ok) throw await refusal(res, "Failed to remove member");
}

/** The org's most recent audit events, newest first (admin only). */
export async function fetchAudit(): Promise<AuditEvent[]> {
  const res = await fetch(`${API_BASE}/org/audit`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw await refusal(res, "Failed to load the audit trail");
  return res.json();
}

export async function getSlackWebhook(): Promise<WebhookSetting> {
  const res = await fetch(`${API_BASE}/org/slack-webhook`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Failed to load webhook setting (${res.status})`);
  return res.json();
}

export async function setSlackWebhook(url: string): Promise<WebhookSetting> {
  const res = await fetch(`${API_BASE}/org/slack-webhook`, {
    method: "PUT",
    headers: await authHeaders(),
    body: JSON.stringify({ url }),
  });
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail ?? "").catch(() => "");
    throw new Error(`Failed to save webhook (${res.status})${detail ? `: ${detail}` : ""}`);
  }
  return res.json();
}

/** The org's single-sign-on domain claim. */
export async function getSsoDomain(): Promise<SsoDomainStatus> {
  const res = await fetch(`${API_BASE}/org/sso-domain`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Failed to load the sign-on domain (${res.status})`);
  return res.json();
}

export async function setSsoDomain(domain: string): Promise<SsoDomainStatus> {
  const res = await fetch(`${API_BASE}/org/sso-domain`, {
    method: "PUT",
    headers: await authHeaders(),
    body: JSON.stringify({ domain }),
  });
  if (!res.ok) throw await refusal(res, "Failed to save the domain");
  return res.json();
}

/** Ask the API to look for the claim's TXT record in the domain's DNS. */
export async function verifySsoDomain(): Promise<SsoDomainStatus> {
  const res = await fetch(`${API_BASE}/org/sso-domain/verify`, {
    method: "POST",
    headers: await authHeaders(),
  });
  if (!res.ok) throw await refusal(res, "Verification failed");
  return res.json();
}

export async function getInboundToken(): Promise<InboundTokenStatus> {
  const res = await fetch(`${API_BASE}/org/inbound-token`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Failed to load the inbound webhook setting (${res.status})`);
  return res.json();
}

/** Issue the org's inbound webhook URL, replacing any earlier one. */
export async function rotateInboundToken(): Promise<InboundTokenCreated> {
  const res = await fetch(`${API_BASE}/org/inbound-token`, {
    method: "POST",
    headers: await authHeaders(),
  });
  if (!res.ok) throw await refusal(res, "Failed to create the webhook URL");
  return res.json();
}

export async function clearInboundToken(): Promise<void> {
  const res = await fetch(`${API_BASE}/org/inbound-token`, {
    method: "DELETE",
    headers: await authHeaders(),
  });
  if (!res.ok) throw await refusal(res, "Failed to turn the webhook off");
}

export async function getMailbox(): Promise<MailboxSetting> {
  const res = await fetch(`${API_BASE}/org/mailbox`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Failed to load mailbox setting (${res.status})`);
  return res.json();
}

export async function setMailbox(
  host: string,
  address: string,
  password: string
): Promise<MailboxSetting> {
  const res = await fetch(`${API_BASE}/org/mailbox`, {
    method: "PUT",
    headers: await authHeaders(),
    body: JSON.stringify({ host, address, password }),
  });
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail ?? "").catch(() => "");
    throw new Error(`Failed to save mailbox (${res.status})${detail ? `: ${detail}` : ""}`);
  }
  return res.json();
}

/** The org's most recent jobs, newest first. */
export async function fetchJobs(): Promise<Job[]> {
  const res = await fetch(`${API_BASE}/jobs`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Failed to load jobs (${res.status})`);
  return res.json();
}

/** Queue a mailbox pull; the work happens in the API's worker. */
export async function extractInbox(
  address: string,
  host: string,
  password: string
): Promise<Job[]> {
  const res = await fetch(`${API_BASE}/exceptions/extract-inbox`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ address, host, password }),
  });
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail ?? "").catch(() => "");
    throw new Error(`Extraction failed (${res.status})${detail ? `: ${detail}` : ""}`);
  }
  return res.json();
}

export async function deleteException(id: string): Promise<void> {
  const res = await fetch(`${API_BASE}/exceptions/${id}`, {
    method: "DELETE",
    headers: await authHeaders(),
  });
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail ?? "").catch(() => "");
    throw new Error(`Delete failed (${res.status})${detail ? `: ${detail}` : ""}`);
  }
}

export async function extractEmail(subject: string, body: string): Promise<Job> {
  const res = await fetch(`${API_BASE}/exceptions/extract`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ subject, body }),
  });
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail ?? "").catch(() => "");
    throw new Error(`Extraction failed (${res.status})${detail ? `: ${detail}` : ""}`);
  }
  return res.json();
}

export async function submitReview(
  id: string,
  action: ReviewStatus,
  edits: Record<string, string> = {}
): Promise<ReviewItem> {
  const res = await fetch(`${API_BASE}/exceptions/${id}/review`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ action, edits }),
  });
  if (!res.ok) throw new Error(`Failed to submit review (${res.status})`);
  return res.json();
}

/** The raw API response for one attachment; the route handler streams it on. */
export async function fetchAttachment(id: string, index: string): Promise<Response> {
  return fetch(
    `${API_BASE}/exceptions/${encodeURIComponent(id)}/attachments/${encodeURIComponent(index)}`,
    { headers: await authHeaders(), cache: "no-store" }
  );
}

/** A spreadsheet attachment's cells. */
export async function fetchAttachmentTable(id: string, index: number): Promise<string[][]> {
  const res = await fetch(
    `${API_BASE}/exceptions/${encodeURIComponent(id)}/attachments/${index}/table`,
    { headers: await authHeaders(), cache: "no-store" }
  );
  if (!res.ok) throw await refusal(res, "Failed to load the table");
  return (await res.json()).rows;
}

/** Queue uploaded documents as one message for the caller's org. */
export async function uploadDocuments(
  files: { name: string; content_base64: string }[],
  note: string
): Promise<Job> {
  const res = await fetch(`${API_BASE}/exceptions/upload`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ files, note }),
  });
  if (!res.ok) throw await refusal(res, "Upload failed");
  return res.json();
}

/** Record the reviewer's choice of customer and SKUs; returns the item as
 *  it now resolves. */
export async function setPicks(id: string, picks: Picks): Promise<ReviewItem> {
  const res = await fetch(`${API_BASE}/exceptions/${encodeURIComponent(id)}/picks`, {
    method: "PUT",
    headers: await authHeaders(),
    body: JSON.stringify({ customer: picks.customer ?? null, lines: picks.lines ?? {} }),
  });
  if (!res.ok) throw await refusal(res, "Failed to save the choice");
  return res.json();
}

/** The org's products whose code or name contains the text. */
export async function searchProducts(query: string): Promise<ProductOption[]> {
  const res = await fetch(`${API_BASE}/org/products?q=${encodeURIComponent(query)}`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw await refusal(res, "Product search failed");
  return res.json();
}

export async function listCustomers(): Promise<CustomerOption[]> {
  const res = await fetch(`${API_BASE}/org/customers`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw await refusal(res, "Failed to load customers");
  return res.json();
}

export async function importMaster(
  kind: "products" | "customers",
  name: string,
  contentBase64: string
): Promise<ImportResult> {
  const res = await fetch(`${API_BASE}/org/${kind}/import`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ name, content_base64: contentBase64 }),
  });
  if (!res.ok) throw await refusal(res, "Import failed");
  return res.json();
}

/** What the org has taught the matcher (admin only). */
export async function listAliases(): Promise<AliasInfo[]> {
  const res = await fetch(`${API_BASE}/org/aliases`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!res.ok) throw await refusal(res, "Failed to load aliases");
  return res.json();
}

export async function deleteAlias(mention: string, customerCode: string | null): Promise<void> {
  const res = await fetch(`${API_BASE}/org/aliases`, {
    method: "DELETE",
    headers: await authHeaders(),
    body: JSON.stringify({ mention, customer_code: customerCode }),
  });
  if (!res.ok) throw await refusal(res, "Failed to delete the alias");
}

/** Orders waiting for export, those changed after it, and past batches. */
export async function fetchExportState(): Promise<ExportState> {
  const res = await fetch(`${API_BASE}/export`, { headers: await authHeaders(), cache: "no-store" });
  if (!res.ok) throw await refusal(res, "Failed to load the export page");
  return res.json();
}

/** Take every waiting order into a batch. */
export async function createExportBatch(profile: string): Promise<ExportBatch> {
  const res = await fetch(`${API_BASE}/export/batches`, {
    method: "POST",
    headers: await authHeaders(),
    body: JSON.stringify({ profile }),
  });
  if (!res.ok) throw await refusal(res, "Export failed");
  return res.json();
}

export async function fetchExportCsv(batchId: string): Promise<Response> {
  return fetch(`${API_BASE}/export/batches/${encodeURIComponent(batchId)}/csv`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
}

export async function getErp(): Promise<ErpConnection> {
  const res = await fetch(`${API_BASE}/org/erp`, { headers: await authHeaders(), cache: "no-store" });
  if (!res.ok) throw await refusal(res, "Failed to load the order system connection");
  return res.json();
}

export async function setErp(kind: string, account: string, key: string): Promise<ErpConnection> {
  const res = await fetch(`${API_BASE}/org/erp`, {
    method: "PUT",
    headers: await authHeaders(),
    body: JSON.stringify({ kind, account, key }),
  });
  if (!res.ok) throw await refusal(res, "Failed to save the connection");
  return res.json();
}

/** Ask the connected system whether it accepts the stored id and key. */
export async function testErp(): Promise<{ ok: boolean; detail: string }> {
  const res = await fetch(`${API_BASE}/org/erp/test`, { method: "POST", headers: await authHeaders() });
  if (!res.ok) throw await refusal(res, "Could not test the connection");
  return res.json();
}

/** Queue bringing in the connected system's products and customers. */
export async function syncErp(): Promise<Job> {
  const res = await fetch(`${API_BASE}/org/erp/sync`, { method: "POST", headers: await authHeaders() });
  if (!res.ok) throw await refusal(res, "Could not start the sync");
  return res.json();
}

/** Queue writing one waiting order into the connected system again. */
export async function sendOrder(orderId: string): Promise<Job> {
  const res = await fetch(`${API_BASE}/export/orders/${encodeURIComponent(orderId)}/send`, {
    method: "POST",
    headers: await authHeaders(),
  });
  if (!res.ok) throw await refusal(res, "Could not send the order");
  return res.json();
}

/** Put a failed job back in the queue: a message that could not be read is read again. */
export async function retryJob(jobId: string): Promise<Job> {
  const res = await fetch(`${API_BASE}/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: "POST",
    headers: await authHeaders(),
  });
  if (!res.ok) throw await refusal(res, "Could not try again");
  return res.json();
}

/** Week by week, how much of each approved order a person had to supply. */
export async function fetchQuality(): Promise<QualityWeek[]> {
  const res = await fetch(`${API_BASE}/org/quality`, { headers: await authHeaders(), cache: "no-store" });
  if (!res.ok) throw await refusal(res, "Failed to load the quality page");
  return res.json();
}
