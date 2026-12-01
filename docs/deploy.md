# Deploying order_desk for a customer

One VM runs everything: the API, a worker, the review UI, Postgres, and a
proxy that handles TLS. This has **not been run end to end** by the build
(no Docker daemon was available); the compose file validates. Do the first
deployment with time to spare.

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

Orders now appear in the queue as they arrive. Approved orders are
downloaded from **Export**.

## What leaves the machine

- The email text and attachments go to the model provider (OpenAI).
- If a Slack webhook is set, a line with the PO number and order total goes
  to Slack on each approval.
- If `SENTRY_DSN` is set, error reports go to Sentry (never request bodies).
- Inbound mail passes through the mail provider before it reaches the VM.

Nothing else is sent anywhere.

## Backups

Everything is in Postgres (orders, emails with their attachments, settings,
the audit trail). Back it up nightly and copy it off the machine:

```bash
docker compose -f compose.prod.yml exec -T postgres \
  pg_dump -U order_desk -Fc order_desk > backup-$(date +%F).dump
```

Restore into an empty database with `pg_restore -U order_desk -d order_desk`.
Keep `deploy/.env` somewhere safe too: without `SETTINGS_ENCRYPTION_KEY` the
stored mailbox password and Slack webhook cannot be read (they would have to
be entered again).

## Upgrades

```bash
git pull
docker compose -f compose.prod.yml up -d --build
```

The API migrates the database schema when it starts. Take a backup first.

## Checks

- `docker compose -f compose.prod.yml ps` — every service is `running`.
- `docker compose -f compose.prod.yml logs api` — JSON lines; each request
  carries a `request_id` you can search for.
- `docker compose -f compose.prod.yml exec api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health').read())"`

## Not covered here

Single sign-on (see `web/.env.local.example`), more than one worker, moving
Postgres to a managed service, and monitoring beyond the logs and Sentry.
