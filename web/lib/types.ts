export type ReviewStatus = "pending" | "approved" | "edited" | "rejected";

export type Role = "admin" | "reviewer";

export interface User {
  email: string;
  orgId: string;
  role: Role;
}

export interface AuditEvent {
  at: string;
  actor: string;
  action: string;
  target: string | null;
  detail: Record<string, unknown>;
}

export interface FieldFlag {
  path: string;
  raw_confidence: number;
  calibrated_confidence: number;
  in_band: boolean;
}

export interface LineItem {
  product_text: string;
  quantity: number | null;
  unit_text: string | null;
  unit_price_text: string | null;
  item_notes: string | null;
}

export interface Extraction {
  customer_po_text: string | null;
  requested_date_text: string | null;
  delivery_address_text: string | null;
  buyer_name_text: string | null;
  notes: string | null;
  line_items: LineItem[];
}

export interface Fulfillment {
  submitted: boolean;
  order_id: string | null;
  reason: string;
  unresolved: string[];
  issues?: string[];
  amends?: string | null;
  for_edits?: Record<string, string> | null;
  notify_error?: string | null;
  by?: string | null;
}

export interface WebhookSetting {
  configured: boolean;
  masked: string | null;
}

export interface MailboxSetting {
  configured: boolean;
  host: string | null;
  address: string | null;
  source?: "org" | "server" | null;
}

/** An org's claim to an email domain for single sign-on. It takes effect
 *  only once verified: the TXT record was found in the domain's DNS. */
export interface SsoDomainStatus {
  domain: string;
  verified: boolean;
  txt_name: string | null;
  txt_value: string | null;
}

export interface InboundTokenStatus {
  configured: boolean;
}

/** Returned once, when the token is created; only its hash is kept. */
export interface InboundTokenCreated {
  token: string;
  url: string;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed";

/** A queued piece of work: one email's extraction, or one mailbox pull. */
export interface Job {
  id: string;
  kind: "extract_email" | "pull_mailbox";
  status: JobStatus;
  attempts: number;
  max_attempts: number;
  error: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  finished_at: string | null;
}

export interface ReviewItem {
  id: string;
  subject: string;
  body: string;
  extraction: Extraction | null;
  field_flags: FieldFlag[];
  asks: string[];
  violations: string[];
  priority: number;
  status: ReviewStatus;
  edits: Record<string, string>;
  fulfillment?: Fulfillment | null;
}
