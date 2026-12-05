# order_desk

Logistics emails arrive as prose. ERPs need structured orders. This turns one
into the other, and puts a human in the loop where the model is unsure.

On this one narrow task, **3600 in-domain examples turn a 4B open model into
something that beats a prompted gpt-4o-mini by 12 F1 points on human-written
out-of-distribution emails**, and cuts its hallucination rate from 0.137 to
0.080 — at a fraction of the inference cost. The comparison is asymmetric on
purpose: one model is fine-tuned, the other is prompted. That asymmetry *is* the
case for fine-tuning a small model on a vertical task.

Around the model: a frozen eval harness, calibrated confidence, a human review
queue, a correction flywheel with two gates, a CI regression gate, and a
multi-tenant service shell.

## Results

Frozen evals, fixed by content hash: **synthetic** (n=1000, 800 with
extractions) and **human OOD** (n=65, 57 with extractions) — real emails written
by people, never used for training. Bootstrap 95% CIs in brackets.

The scorer itself is pinned by two known answers: feeding it the gold labels
scores 1.0, feeding it empty predictions scores 0.0. A metric you have not tried
to break is a metric you cannot trust.

| model | synthetic F1 | human OOD F1 | hallucination (OOD) | blended precision |
|---|---|---|---|---|
| qwen3-4b, prompted | 0.7168 | 0.7156 | — | — |
| qwen3-30b-a3b, prompted | 0.7708 | 0.8187 | — | — |
| gpt-4o-mini, prompted | 0.8485 | 0.8211 `[.767,.869]` | 0.137 | — |
| qwen3-4b + QLoRA (r=8) | 0.9978 | 0.9508 `[.927,.973]` | 0.090 | 0.50 |
| **qwen3-4b + flywheel** ← deployed | 0.9972 | 0.9418 `[.909,.967]` | 0.080 | **1.00** |

**The deployed model is not the one with the highest frozen-eval score.** It
gives up 0.009 F1 — well inside the bootstrap interval, i.e. indistinguishable
at n=65 — to eliminate an entire failure mode. On emails that blend an order
with an unrelated enquiry, the higher-scoring checkpoint extracts the enquiry as
a line item; precision on those goes **0.50 → 1.00**, while recall on
question-phrased genuine orders holds at 1.00 (no over-suppression). A frozen
eval cannot see that. A targeted gate can. → [Phase 9](docs/phase9_milestone.md)

Two more findings worth the space:

- **Rank ablation contradicts the synthetic score.** r=32 scores *higher* on
  synthetic (0.9989 vs 0.9978) and *lower* on human OOD (0.9446 vs 0.9508). The
  extra capacity overfits the synthetic distribution. r=8 ships, because the
  column that matters is the out-of-distribution one.
  → [rank ablation](docs/baselines/phase3_r16_breakthrough.md)
- **Data past ~1000 examples buys almost nothing.** On synthetic, r=16:
  500 → 0.9918, 1000 → 0.9957, 2000 → 0.9974, 3600 → 0.9975. Measured on
  synthetic only — the honest caveat is that the curve was never run on human
  OOD. → [data curve](docs/baselines/phase3_curve.md)

## What it does

```
.eml│IMAP →  ingest     MIME parsing, HTML→text, pluggable EmailSource
      →  route         LangGraph: order / amendment / enquiry
      →  extract       fine-tuned 4B adapter, constrained decoding (xgrammar)
      →  calibrate     isotonic; per-field confidence bands
      →  review        a human corrects fields, adds/removes lines, then
                       approves or rejects — Next.js UI, org-scoped queue
      →  resolve       product text → SKU (exact, then fuzzy ≥80)
      →  fulfil        ERP sink + the org's Slack webhook
```

The review flow is **two-step and idempotent**: saving corrections only records
them (the model's raw extraction stays untouched — it is the flywheel's
signal), while Approve validates that every field is filled and sends the order
**once** — corrections made after a send go out as an *amendment* carrying the
original order id, and a broken webhook cannot void a receipt (the failure is
reported on it instead, including "no notification channel configured"). An
email the classifier wrongly routed away can be rescued: the reviewer builds
the order in an empty form. **Live extraction runs from the UI** — paste one
email, or pull the org's mailbox over IMAP — recent unseen messages go through
OpenAI routing and the Modal-served adapter into the caller's org queue.
Mailbox credentials and the Slack webhook are per-org settings on `/settings`
(admin-edited; secrets are stored server-side and never echoed back).

Reviewer edits feed the flywheel: corrections become training examples, the
model retrains, and **two gates** decide whether it ships — a targeted gate (did
the fix work?) and a no-regression gate (did anything else break?). A **CI job**
reads the committed eval reports and fails the build if the production adapter
regresses beyond tolerance. → [Phase 10](docs/phase10_milestone.md)

## Run the demo

No GPU needed. The review queue is a committed seed of 66 exceptions produced by
one GPU run; the API reads it offline.

```bash
uv sync
cp .env.example .env                       # set JWT_SECRET (openssl rand -base64 32)

export JWT_SECRET=$(grep '^JWT_SECRET=' .env | cut -d= -f2-)
export DATABASE_URL=sqlite:///data/order_desk.db    # or postgresql+psycopg://...
uv run python scripts/reset_review_queue.py         # the 66 samples + demo accounts
ERP_SINK_PATH=data/erp_orders.json \
uv run uvicorn order_desk.api.app:app --port 8000   # terminal 1
```

`DATABASE_URL` puts the queue, org settings, accounts, jobs and the audit trail
in one database (SQLite here, Postgres in production; the schema migrates on
start). Without it the API still runs on the old file stores, but accounts,
jobs and the audit trail then live in memory and are gone on restart. Coming
from the file stores: `uv run python scripts/import_legacy_data.py` once.

Without `ERP_SINK_PATH`, an approval is recorded but goes nowhere downstream —
and the UI says so rather than claiming otherwise. Slack is per-org: an admin
pastes the org's incoming-webhook URL on `/settings` (`SLACK_WEBHOOK_URL` in
the environment is the server-wide fallback). With neither, the receipt says
"no notification channel configured" rather than implying anyone was told.

```bash
cd web && npm install
cp .env.local.example .env.local           # AUTH_SECRET + the same JWT_SECRET
npm run dev                                # terminal 2
```

Open `localhost:3000`. Sign in as `demo-admin@order-desk.test` / `demo1234`.
Registering instead founds a new org with an empty queue — the sample queue
belongs to the demo org. `reset_review_queue.py` restores it after a demo.

Live extraction additionally needs `OPENAI_API_KEY` (routing) and the adapter
served on a GPU (Modal + vLLM; `scripts/modal_vllm.py`). Emails arrive two
ways, both set on `/settings`: a mailbox the Extract button pulls (a Gmail-style
**app password**, not the account password), or an inbound webhook URL the mail
provider posts to. Either way the email is stored, queued and extracted by a
worker — once, however often it is delivered — and the queue page shows the
progress. Items born from live extraction are deletable in the UI; the 66
committed seed emails are not.

**Orders in attachments.** `EXTRACTION_BACKEND=api` needs only
`OPENAI_API_KEY`: a model API reads the email and its PDFs, scans, photos and
spreadsheets, and lines are matched to the org's own product list (imported on
`/settings`). The email text and attachments go to the model provider. The
reset also loads a second demo org built for this — sign in as
`demo-electrical@order-desk.test` / `demo1234`. The UI reads in English,
简体中文 and 繁體中文; admins download approved orders as a CSV on `/export`.

**Straight into the customer's system.** An org on Unleashed connects on
`/settings`: approved orders are written there as Parked drafts and its
products and customers are read from it. Written from Unleashed's
documentation, not yet run against a live account; `scripts/mock_unleashed.py`
stands in for a demo (`UNLEASHED_API_URL=http://localhost:9500`) and
`scripts/erp_check.py` checks a real one. → [Phase 14](docs/phase14_milestone.md)

**On a prospect's own orders:**

```bash
uv run python scripts/customer_eval.py --org org-acme \
    --history orders/ --truth erp_export.xlsx --baseline
```

scores past order emails against what was keyed into their system and writes
a one-page report under the git-ignored `results/`. One VM for a customer:
[deploy](docs/deploy.md). → [Phase 13](docs/phase13_milestone.md)

Also on `/settings`: the company email domain for single sign-on (one OIDC
provider per deployment; `web/.env.local.example`). Admins see who did what on
`/audit`. Logs are JSON with a request id; `SENTRY_DSN` turns on error
tracking; `/ready` checks the database, the queue and, on a deployment, that
the backups keep coming.

## What is honest about this

Every one of these is stated in the milestone docs too, not just here.

- **The flywheel's corrections are synthetic.** The loop is closed end to end —
  a reviewer edits fields in the UI, the corrected order reaches the ERP, and the
  edits become training signal. But the 150 corrections used to retrain were
  *generated*, so the experiment could be controlled. This proves the mechanism
  and the gates, not reviewer-driven improvement at scale.
- **Human OOD is n=65.** The CIs are wide. Every claim above is stated with one.
- **The ERP is a mock.** Vendor-specific, needs credentials, not reproducible.
  Slack is real (an outbound webhook is). Stripe is real, in test mode.
- **The classifier misroutes** emails that blend an order with a question —
  a routing-layer limit the extraction adapter cannot fix. Documented, not hidden.
- **Tenant isolation is application-layer**, keyed on `org_id`, not database RLS.
  Cross-tenant ids return *not found* rather than *forbidden*, so id enumeration
  reveals nothing — Postgres row-level security is the natural next step.
- **Billing is subscription-only, test mode.** No metered billing, webhooks or
  invoice reconciliation.
- **Invites are simplified** (an admin sets a reviewer's password). SSO is one
  identity provider per deployment; an org proves its email domain with a DNS
  TXT record before anyone is let in by it.
- **Org secrets are encrypted at rest** (Fernet) under a key from the
  environment — not a vault, and there is no key rotation.
- **Jobs are at-least-once**, made safe by idempotent handlers. A message whose
  read fails six times over a quarter of an hour is put in the queue unread,
  to be keyed by hand or read again.
- **Not run:** a cloud deployment (the production stack has run on a laptop
  only), a real identity provider, a real Postmark delivery, a real Sentry
  project, a live Unleashed account. → [Phase 12](docs/phase12_milestone.md)
- **The attachment path is measured on invented data only:** 89% of order
  lines right before review (95% interval 80-100%) on 11 scored demo orders;
  every product the system filled in was right, the rest it left for a person.
  No real customer's orders, scans or handwriting have been run, and only a
  generic export layout ships. → [Phase 13](docs/phase13_milestone.md),
  [Phase 14](docs/phase14_milestone.md)
- **The adapter is served from one Modal endpoint.** Single point of failure.

## Layout

| | |
|---|---|
| `src/order_desk/` | eval harness, SFT data, pipeline, API, flywheel, fulfilment |
| `web/` | Next.js review UI (server components, Auth.js, no token in the browser) |
| `scripts/` | training, eval, smoke tests, queue reset |
| `docs/` | one milestone per phase |
| `data/`, `results/` | frozen fixtures, committed eval reports |

Over 850 tests (more with a Postgres to run them on). One milestone per phase:
[corpus notes](docs/corpus_notes.md) and [audit](docs/audit_report.md) (1) ·
[baselines](docs/baselines/phase2_milestone.md) (2) ·
[fine-tune](docs/baselines/phase3_milestone.md) (3) ·
[service](docs/phase4_milestone.md) + [calibration](docs/phase4_calibration.md) (4) ·
[pipeline](docs/phase5_milestone.md) (5) · [ingest](docs/phase6_milestone.md) (6) ·
[review UI](docs/phase7_milestone.md) (7) · [fulfilment](docs/phase8_milestone.md) (8) ·
[flywheel](docs/phase9_milestone.md) (9) · [CI gate](docs/phase10_milestone.md) (10) ·
[multi-tenancy](docs/phase11_milestone.md) (11),
[one database, queued jobs, inbound webhook, logs, SSO](docs/phase12_milestone.md) (12) ·
[attachments, product matching, customer evaluation, export](docs/phase13_milestone.md) (13).