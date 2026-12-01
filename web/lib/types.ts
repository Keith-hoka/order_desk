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
  for_picks?: Picks | null;
  notify_error?: string | null;
  by?: string | null;
}

/** Why an item needs a person, on the API extraction path: a code, the field
 *  it concerns (if any) and parameters -- never a confidence number. */
export interface Check {
  code:
    | "required_missing"
    | "model_unsure"
    | "multiple_orders"
    | "attachment_unread"
    | "attachment_truncated"
    | "attachments_not_read"
    | "extraction_failed"
    | "sku_unresolved"
    | "sku_fuzzy"
    | "sku_history"
    | "customer_unresolved"
    | "quantity_below_moq"
    | "quantity_above_max"
    | "unit_mismatch";
  path: string | null;
  params: Record<string, string | number>;
}

/** The reviewer's choices: the customer's code and a SKU per line index. */
export interface Picks {
  customer?: string | null;
  lines?: Record<string, string>;
}

export interface ProductOption {
  sku: string;
  name: string;
  unit?: string;
  score?: number;
}

export interface CustomerOption {
  code: string;
  name: string;
}

/** How a line's product was matched to one of the org's SKUs. */
export interface LineResolution {
  sku: string | null;
  name: string | null;
  method:
    "code" | "alias" | "name" | "fuzzy" | "history" | "pick" | "unresolved";
  score: number;
  candidates: ProductOption[];
}

export interface Resolution {
  customer: { code: string; name: string; method: string } | null;
  lines: LineResolution[];
}

export interface AliasInfo {
  mention: string;
  sku: string;
  customer_code: string | null;
  source: string;
  uses: number;
}

export interface ImportResult {
  imported: number;
  rejected: { row: number; reason: string }[];
  deactivated?: number;
}

/** An attachment of the item's message. */
export interface DocumentInfo {
  index: number;
  filename: string;
  media_type: string;
  size: number;
  status: "read" | "truncated" | "unread";
  reason: string | null;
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
  checks: Check[];
  documents: DocumentInfo[];
  sender?: string | null;
  picks: Picks;
  resolution: Resolution | null;
  /** what stops an approve right now, as field paths; empty when it can go */
  blockers: string[];
}

export interface ExportOrder {
  order_id: string;
  item_id: string | null;
  order_date: string;
  customer_name: string | null;
  customer_po: string | null;
  amends: string | null;
  lines: { sku: string; product_name: string; quantity: number }[];
  /** the reference the org's own system gave the order once it was written there */
  erp_ref: string | null;
  /** why the last attempt to write it there failed, if it did */
  erp_error: string | null;
}

export interface ExportProfile {
  name: string;
  label: string;
  note?: string | null;
}

export interface ExportBatch {
  id: string;
  profile: string;
  created_by: string;
  created_at: string;
  order_count: number;
}

export interface ExportState {
  profiles: ExportProfile[];
  waiting: ExportOrder[];
  changed: ExportOrder[];
  batches: ExportBatch[];
  sent: ExportOrder[];
  /** the system approved orders are written into, when the org has connected one */
  erp: string | null;
}

/** One week of approved orders: how much of them a person had to supply. */
export interface QualityWeek {
  week: string;
  orders: number;
  untouched: number;
  lines: number;
  lines_picked: number;
  fields_corrected: number;
  unread: number;
}

/** The org's connection to its own order system. The key is never returned. */
export interface ErpConnection {
  configured: boolean;
  kind: string | null;
  name: string | null;
  account: string | null;
}
