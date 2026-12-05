# Phase 14: matching accuracy, one ERP written to directly, a real deployment

Three things a first customer needs, done on 2026-12-01. What ran, where, and
what did not.

## Matching: why the demo scored 81%, and what changed

Of the 37 scored demo lines, 7 were wrong, all in matching a customer's
wording to a product (every quantity was right): 4 had the right product
ranked first but under the similarity threshold; 2 were a wrong variant,
taken as the first of several equal candidates; 1 named a family without its
colour. The old matcher would also have matched "16A single pole breaker" to
the 20A breaker at 91%.

The matcher now accepts a product only when it is the one product that has
every word the customer wrote: sizes and ratings must agree exactly, plain
words may be plurals or simple typos, courtesies are dropped. Products that
fit equally are never picked between, unless this customer has ordered
exactly one of them before (a new purchase history, taught by approvals, by
the evaluation's earlier orders and by an older sales export:
`import_master.py purchases`, `customer_eval.py --purchases`).

| Demo evaluation (11 orders, 37 lines, real model, 47 calls) | before | now |
|---|---|---|
| Lines right before review | 81% (73–90) | 89% (80–100) |
| Of the lines the system filled in, right | 30 of 32 | 33 of 33 |
| Lines left for a person | 5 | 4 |
| Orders fully right | 45% | 73% |
| Day one, nothing learned | 78% | 86% |

The four lines left are variants the customer did not name and had never
ordered. On this invented data that is the ceiling without asking someone;
real customers reorder the same things, and only their data can say how much
that helps. A model-assisted pick among candidates was not built: on this
data it would add about one line.

The evaluation itself was wrong in one way: an order with no product matched
was never paired with its ERP order, so the hardest orders were left out of
the score. Pairing now also counts quantities. The report shows two more
figures: of the lines the system filled in, how many were right; and how
many it left for a person.

## Orders written straight into Unleashed

An org connects on Settings (API id and key, stored encrypted, never shown
again). From then on an approved order is written into Unleashed by a job as
a **Parked** draft at the prices Unleashed reports for that customer; the
order number comes back and shows on Export. A refusal shows with
Unleashed's own words and can be sent again. Products and customers can be
brought in from Unleashed instead of imported from files. An order with no
connection still waits for the CSV export.

**Not run against a live Unleashed account.** It is written from Unleashed's
documentation and tested against a stand-in built from the same pages
(`scripts/mock_unleashed.py`). `scripts/erp_check.py` is the first thing to
run on a real account; a free 14-day trial can use the API. Open in the
documentation, so to be settled there: how half a cent is rounded (half up
here); what a repeated POST to one order id returns; the shape of an error
body. Refused rather than guessed: a customer with a standing discount, a
product with no sell price.

Why Unleashed: one call makes a draft order, a repeat is detectable, and the
API comes with the plan. Cin7 Core needs two or three calls with an unclear
quote step, no protection against duplicates, and sells its API as an
add-on. MYOB needs an approved, paid developer membership (from $110 a
month) and an OAuth consent per company file, and its terms restrict sending
its data to AI models.

## A real deployment, with backups

`deploy/compose.prod.yml` was run for the first time (Docker on a laptop,
`APP_DOMAIN=localhost`). The web image did not build: Next.js 16 no longer
accepts `middleware.ts` as written (now `proxy.ts`). After that: sign-up and
sign-in over HTTPS, an order email posted to the inbound webhook through the
proxy, read by the worker, approved and exported. A `backup` service dumps
the database daily into `deploy/backups/`; `deploy/restore.sh` puts one back.
Drill: database volume deleted, restored, every table's row count identical.

Not run: a cloud VM, a public hostname with a real certificate, a real mail
provider, copying dumps off the machine (documented, not automated). There
is no throttling of sign-in attempts.

## Before the first paying customer (2026-12-02)

Five gaps closed after the phase above.

- **What a month may cost.** `MONTHLY_READ_LIMIT` caps how many messages the
  model reads for an org in a calendar month. Past it, nothing more is sent
  to the model. Before this only a legacy route was capped: a forwarding loop
  into the inbound webhook had no ceiling.
- **A message the model never read is not lost.** When a read fails for good
  (the limit, or every retry spent) the message is put in the review queue as
  it arrived, flagged, with Slack told if a webhook is set; "Read it again"
  retries it. A re-read never replaces a placeholder someone has started
  keying.
- **Guessing a password.** Five wrong passwords for an address in a quarter
  of an hour and it is refused until the quarter hour is over, whether or not
  the address has an account. Counted in the API process: a restart forgets.
- **Backups leave the machine.** The `offsite` service copies each dump to an
  S3-compatible bucket hourly (run against a local S3 server; not yet a cloud
  bucket).
- **CI sees the web app.** A Playwright smoke test drives the production
  build against the API (sign-in, an order, every page, the lockout); CI also
  audits dependencies, scans for secrets and runs bandit. The first audit
  found known vulnerabilities in pyjwt, urllib3 and Next.js 16.2.10 (one a
  proxy bypass): all dependencies were upgraded, Next.js to 16.4.6. First run
  on 2026-12-03, on pull request #1 and again on main after the merge: the
  `test`, `web` and `security` jobs passed both times.

## Three more from the first gap list (2026-12-02)

- **Changing the signing secret.** `JWT_SECRET_PREVIOUS` keeps tokens signed
  with the old secret valid while the new one takes over: set it for an hour,
  then remove it. (The web's session secret and the settings encryption key
  are separate; changing the latter still means re-entering stored secrets.)
- **How long messages are kept.** With `RETAIN_MESSAGES_DAYS` set, the worker
  removes the stored email, its attachments and the copy of its text from
  orders decided longer ago than that; the order itself stays, and an order
  still waiting is never touched. `scripts/org_data.py` exports everything
  held for one org as a file, or deletes it. Backups still hold deleted data
  until they age out.
- **Quality, from what happened.** `/quality` (admins) shows per week how many
  orders were approved as they came, how many lines the system matched
  without a person picking, how many fields were corrected and how many
  messages the model never read. It is read off the audit trail and the
  items, not measured against a benchmark.

## Knowing when it is down (2026-12-04)

`/ready` used to say ready while the worker was dead. It now answers 503
with `"queue": "QueueStalled"` when an order has waited a quarter of an hour
and no job was started or finished in that time; a backlog behind a busy
worker does not count. The proxy lets an outside monitor reach it at
`/api/ready`, and `docs/deploy.md` says what to point at it and what each
answer means.

The suite passed on SQLite and on Postgres. Not run: a real monitor. The
changed Caddyfile was not loaded by Caddy on the day (no Docker); it was the
day after, below.

## What is kept after an order is read (2026-12-05)

Two places kept a customer's message longer than the product said, and one
wrote a secret where it should not be.

- **At the model provider.** The reading call did not set `store`, and
  OpenAI's Responses API keeps a response for at least 30 days unless told
  otherwise (its documentation, read on 2026-12-04). The call now sends
  `store=False`. What OpenAI keeps for its own abuse monitoring is not ours
  to switch off.
- **In the job of a pasted message.** A message pasted into the review page
  is carried by its job, not stored as an email, and nothing ever took it
  out: the retention sweep and deleting the item removed the item's copy
  only. Both now take the text out of the job too. A job that has yet to
  run keeps its message.
- **In the proxy's log.** No access log is kept, because the inbound
  webhook's token is part of its URL. But a request Caddy cannot pass on is
  written to its error log, URL included: with the API stopped, one POST to
  an inbound URL left the token in `docker logs`. Caddy's log now masks it
  (`/inbound/[token]`), as the API's own log does. The error line stays, so
  a stopped API still shows there. With debug logging on, one more field
  carried the token; it is masked too.

The suite passed on SQLite and on Postgres. The Caddyfile was run on Caddy
2.11.9 with stand-ins for the API and the web app: `/api/ready` and
`/api/inbound/*` reach the API with `/api` taken off, every other path goes
to the web app, a 503 from the API comes back as 503, and with the API
stopped both answer 502.

The whole stack was then built from the commit and run on a laptop
(`APP_DOMAIN=localhost`, a placeholder for the model key). Through the
proxy, `/api/ready` answered 200; 502 with the API stopped; 503 naming the
database with Postgres stopped; and 503 with `QueueStalled` with the worker
stopped and a job in the queue dated twenty minutes back, then 200 once the
worker was started and took it. An inbound POST was refused for its unknown
token with the API up and answered 502 with it stopped; the token was not
in the proxy's log either time, nor in the API's. Not run: a server other
than a laptop, a model call with a real key, a real monitor.

## Knowing when the backups stop (2026-12-05)

A backup that had stopped showed only to someone who looked: `docker compose
ps` marked `backup` or `offsite` unhealthy and nobody was told. `/ready` now
reads the folder those two services write to and answers 503 with
`"backup": "BackupStale"` when the newest dump is more than 26 hours old,
and with `"offsite": "OffsiteStale"` when `BACKUP_REMOTE` is set and no copy
off the machine has worked for three hours (the limits their own health
checks use). The outside monitor already polls that address, so there is
nothing more to set up. A late backup therefore reads as "not ready" while
orders are still being taken; the answer names the check. The API is given
the folder read-only: it sees how old a dump is and cannot open one.

The suite passed on SQLite and on Postgres. The stack was run on a laptop
again: 200 with a fresh dump; 503 with the dump's date set back 27 hours and
200 once the backup service had written a new one; 503 with `BACKUP_REMOTE`
set and the offsite service not started, 200 once it had copied (to a folder
standing in for a bucket), and 503 with its last success dated four hours
back. Not run: a day without a backup in real time, a cloud bucket.
