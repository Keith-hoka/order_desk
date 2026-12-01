# Deploying order_desk for a customer

One VM runs everything: the API, a worker, the review UI, Postgres, a nightly
backup, and a proxy that handles TLS.

**What has been run** (2026-12-01, on a laptop with Docker, `APP_DOMAIN=localhost`):
the whole stack from these files; sign-up and sign-in over HTTPS; an order
email posted to the inbound webhook through the proxy, read by the worker,
approved and exported; a backup, the database deleted, and a restore that
brought every row back. **Not run:** a cloud VM, a public hostname with a
real certificate, a real mail provider. Do the first deployment with time to
spare.

## What you need

- A VM in Sydney (`ap-southeast-2` / `australia-southeast1`): 2 vCPU, 4 GB,
  40 GB disk, Ubuntu LTS, Docker with the compose plugin.
- A hostname, e.g. `orders.yourname.com.au`, with a DNS **A record** pointing
  at the VM. Ports 80 and 443 open.
- An OpenAI API key (the model that reads the orders).
- An inbound email provider that can POST to a webhook (Postmark is the one
  the code was written against).

## First start

```bash
git clone <this repository> order_desk && cd order_desk/deploy
cp .env.example .env        # fill in every value
docker compose -f compose.prod.yml up -d --build
```

Open `https://<APP_DOMAIN>`, choose **Create an organisation**, and sign up:
that account is the org's admin. Then set `SIGNUP_OPEN=0` in `deploy/.env` and
run `docker compose -f compose.prod.yml up -d` again: until you do, anyone who
finds the address can found an org of their own and spend your model key.
Then, on **Settings**:

1. **Products and customers** — import the customer's product list and
   customer list (`.xlsx` or `.csv` from their own system).
2. **Inbound email** — create the webhook URL (shown once). In the mail
   provider's inbound settings, paste it as the webhook; in the customer's
   mail system, forward their orders address to the provider's inbound
   address. A staff member can also forward any single email there.
3. **Members** — add the people who will review orders.

4. **Order system** (optional) — for a customer on Unleashed, enter their
   API id and key (in Unleashed: Integration > Unleashed API Access), press
   **Test connection**, then **Bring in products and customers** instead of
   step 1. Approved orders are then written into Unleashed as Parked drafts.
   Run `scripts/erp_check.py` against the account first: the connector has
   not yet met a live Unleashed.

Orders now appear in the queue as they arrive. Approved orders are
downloaded from **Export**, or show there with their Unleashed number.

## What leaves the machine

- The email text and attachments go to the model provider (OpenAI).
- If a Slack webhook is set, a line with the PO number and order total goes
  to Slack on each approval.
- If an order system is connected, each approved order goes to it, and its
  product and customer lists are read from it.
- If `SENTRY_DSN` is set, error reports go to Sentry (never request bodies).
- Inbound mail passes through the mail provider before it reaches the VM.

Nothing else is sent anywhere.

## Backups

Everything is in Postgres (orders, emails with their attachments, settings,
the audit trail). The `backup` service dumps it into `deploy/backups/` when
the stack starts and every 24 hours after, and deletes dumps older than 14
days (`BACKUP_KEEP_DAYS` in `deploy/.env`). `docker compose ps` shows `backup`
as unhealthy when the newest dump is more than 26 hours old.

**Turn on the off-site copy**: a dump on the VM's own disk is lost with the
VM. Fill in the `BACKUP_REMOTE` and `RCLONE_CONFIG_OFFSITE_*` lines of
`deploy/.env` for any S3-compatible bucket (private, encrypted at rest) and
start the stack with `--profile offsite`; the `offsite` service then copies
every dump there hourly and shows unhealthy after three hours without a
successful copy. It never deletes at the far end: set how long dumps are kept
with a lifecycle rule on the bucket. A dump holds the customer's whole data;
treat it like the database. (Run on 2026-12-02 against a local S3-compatible
server; not yet against a cloud bucket.) Keep
`deploy/.env` somewhere safe too: without `SETTINGS_ENCRYPTION_KEY` the stored
mailbox password and Slack webhook cannot be read (they would have to be
entered again).

To put the database back from a dump (everything entered after it is lost):

```bash
cd deploy && ./restore.sh backups/order_desk-20261201T020000Z.dump
```

Practise this once before a customer depends on it.

## Upgrades

```bash
git pull
docker compose -f compose.prod.yml up -d --build
```

The API migrates the database schema when it starts. Take a backup first.
If the off-site copy is on, keep `--profile offsite` on every `up`: without it
that service is not started again.

## Checks

- `docker compose -f compose.prod.yml ps` — every service is `running`; `api`,
  `postgres` and `backup` say `healthy`.
- `docker compose -f compose.prod.yml logs api` — JSON lines; each request
  carries a `request_id` you can search for.
- `docker compose -f compose.prod.yml exec api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health').read())"`

## Housekeeping

- **Retention**: `RETAIN_MESSAGES_DAYS` in `deploy/.env` removes a decided
  order's email and attachments after that many days.
- **A customer leaves, or asks what is held**: inside the `api` container,
  `python scripts/org_data.py export --org <id> out.json`, then `delete`.
  (The scripts folder is not in the image yet: run it from a checkout with
  `DATABASE_URL` pointing at the database.)
- **Changing `JWT_SECRET`**: put the old value in `JWT_SECRET_PREVIOUS`, set
  the new `JWT_SECRET` for `api`, `worker` and `web`, restart, and remove the
  previous one an hour later.

## Not covered here

Single sign-on (see `web/.env.local.example`), more than one worker, moving
Postgres to a managed service, and monitoring beyond the logs and Sentry.
