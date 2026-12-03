# Phase 12 milestone — the five gaps that would hurt first in production

Through Phase 11 the project proved a mechanism: its state lived in a JSON
file rewritten whole on every review, extraction held an HTTP request open for
minutes, email arrived when someone clicked a button, nothing recorded who did
what, and sign-in was a password. This phase closes those five gaps, in the
order they would hurt, each usable on its own. The ML core is untouched; the
eval-regression gate still passes.

## 12.1 One database, an audit trail, one identity store

Every store keeps its Protocol and gains a SQL implementation behind
`DATABASE_URL`: SQLAlchemy 2 with Alembic migrations shipped in the package,
SQLite for one machine and Postgres in production, the same contract tests
running against in-memory, SQLite and Postgres. A review decision is a row
update under a row lock, so two reviewers no longer erase each other — the
whole-file rewrite is gone. Webhook URLs and mailbox passwords are
Fernet-encrypted at rest; a database with no key material refuses to start.

An append-only `audit_log` records review decisions, deletions, extractions,
settings changes, membership changes and sign-ins, each with its actor; admins
read it at `GET /org/audit` and on `/audit`, and a fulfilment receipt says who
approved it. Accounts moved from the web app's own SQLite into the API
(`/auth/login`, `/auth/signup`, `/org/members`); the web server holds no user
data and asks under a 60-second service token that is refused everywhere else.
The web's existing bcrypt hashes verify unchanged.

## 12.2 Extraction as queued jobs

`POST /exceptions/extract` and `/extract-inbox` return `202` with the job. A
`jobs` table in the same database is claimed with one statement
(`UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED) RETURNING`), which
two workers cannot win twice on Postgres and SQLite alike. A failing job is
retried six times with exponential backoff — a quarter of an hour in all —
and a job left running by a dead worker is reclaimed. The API runs a worker
thread unless `WORKER_EMBEDDED=0`; `python -m order_desk.worker` is the same
loop as its own process. The queue page shows each job's progress and the
items as they land.

## 12.3 Inbound email by webhook

`POST /inbound/{token}` accepts raw `message/rfc822` or Postmark's inbound
JSON. The token is per org, shown once, stored as a SHA-256. Every received
message goes into `inbound_emails` — as the bytes that arrived, attachments
and non-UTF-8 text intact — keyed by org and Message-ID, in the same
transaction that queues its extraction. A provider's retry, or a mailbox pull
that overlaps a webhook, is answered as a duplicate and extracted once.

## 12.4 Logs, error tracking, readiness

Logs are JSON (structlog). A request's lines carry `request_id` (an incoming
`X-Request-ID` is honoured if it is plain, and echoed), `org_id` and `actor`;
a job's carry `job_id`. Unhandled errors go to Sentry when `SENTRY_DSN` is
set, never with request bodies. `/ready` checks the database and the queue;
`/health` stays a liveness probe.

## 12.5 Single sign-on

One generic OIDC provider per deployment, alongside password sign-in. An org
claims its email domain on `/settings` and proves it by publishing a DNS TXT
record; until that is found the claim routes nobody. On a first sign-in the
API provisions a reviewer in the org that proved the verified email's domain;
a returning user is found by (issuer, subject). An unverified email, an
unproven or public mailbox domain, an address that has an account in another
org, or one already signed in by a different identity is refused, and the
login page says why.

## What ran, and where

- The suite: 658 tests on the in-memory stores and again on SQLite; 739 on a
  real Postgres 18.4 (the extra ones are the Postgres halves of the contract
  tests, including eight threads racing to claim forty jobs).
- In a browser, against Postgres: sign-in, edit and approve, the audit page,
  an API restart with the receipt and trail still there, sign-up, the settings
  panels; a mailbox pull through the queue with a canned extractor and a fake
  IMAP server, a second pull deduped, jobs queued while the API was down
  running after it came back; a webhook URL created, posted to, deduped,
  turned off; single sign-on against `scripts/mock_oidc.py`, refused before
  the domain was claimed and provisioned after.
- Three fresh-context reviews, one fix pass each.

## Honest limits

- **Not run:** `docker compose up` (no Docker daemon on the build machine;
  the file validates), the GitHub workflow, a real mailbox and the real
  pipeline through the queue, a real Postmark delivery, a real identity
  provider, a real Sentry project.
- **Tenant isolation is still application-layer.** Postgres row-level
  security is the next step now that there is a Postgres.
- **Jobs are at-least-once.** Handlers are idempotent (a job's item id is
  derived from the job) rather than transactional with the rows they write. A
  job that exhausts its attempts stays failed, and its email is not picked up
  again by a later pull; there is no re-queue action.
- **Two reviewers approving the same item in the same instant can send two
  orders.** It predates this phase; the audit trail shows both.
- **The identity provider is one per deployment**, not per org. Entra ID
  needs the `email_verified` claim configured. The DNS check of a domain claim
  was exercised with a stand-in resolver in tests and a live lookup of a
  record that does not exist, not with a real claimed domain.
- **A removed SSO member is provisioned again on their next sign-in** while
  the domain claim stands; removal sticks only for password accounts.
- **The inbound token is part of the URL**, so a web server's access log
  records it: the app's own request log masks it; run uvicorn with
  `--no-access-log`.
- **The legacy file stores are kept**, superseded. Without `DATABASE_URL`
  accounts, jobs and the audit trail live in memory.
- SAML, PDF attachments and a frontend test suite stayed out of scope.
