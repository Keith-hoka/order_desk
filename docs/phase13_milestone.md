# Phase 13 milestone — ready to show a customer

Phase 12 made the service safe to run. This phase makes it something a small
wholesaler can be shown on their own orders: it reads the attachments orders
really arrive in, matches lines to the customer's own product list, measures
itself against what their staff keyed, and hands approved orders back as a
file their system imports. The fine-tuned adapter and its eval gate are
untouched and still pass; the new path sits beside it.

## 13.1 Orders in attachments

`EXTRACTION_BACKEND=api` sends the email and its attachments to a model API
(structured output against the order schema) instead of the adapter, which
reads the body only. Digital and scanned PDFs, photos, Excel and CSV are read;
each attachment is typed from its bytes, capped (10 MB, 10 pages, 500 rows),
and shown on the item as read, truncated or unread with the reason. Nothing is
dropped silently. The model reports what it could not read; those become
checks on the item, never an invented confidence. A reviewer opens the
attachment beside the fields, and can upload a file instead of an email.

## 13.2 The customer's own products and customers

An org imports its product and customer lists (CSV or XLSX, English or Chinese
headers). A line resolves by code, then that customer's alias, the org's
alias, exact name, then fuzzy match; a line that does not resolve blocks
approval and offers candidates. The reviewer's pick is learned as an alias for
that customer, so the same wording resolves next time. Forwarded orders are
unwrapped to the original sender.

## 13.3 Prove it on their orders

`scripts/customer_eval.py` takes a prospect's past order emails and their ERP
export, pairs each email with the order it became, learns from the earlier
70% the way a review would, and scores the rest: the share of ERP order lines
reproduced with the right product and quantity before any review, with a
bootstrap interval, the day-one baseline and how well wrong orders were
flagged. The report is one page in English, 简体中文 and 繁體中文; every figure
can be recomputed from the CSVs beside it. Output stays under the git-ignored
`results/`.

## 13.4 A file their system imports

With a database, approved orders are stored and `/export` sends them out as a
batch CSV. An order is in one batch only, a batch downloads identically again,
and an order corrected after export is listed as changed rather than sent
twice. Layouts are data files; the generic one ships.

## 13.5 Demo, Chinese, deploy

A second demo org — an invented electrical wholesaler with 225 products, 15
customers and 36 orders across seven formats — loads with the demo reset
(`demo-electrical@order-desk.test`). The review UI reads in English, 简体中文
and 繁體中文. `deploy/` and [deploy.md](deploy.md) describe one VM running the
API, a worker, the UI, Postgres and a TLS proxy.

## Measured

On the demo org (synthetic, 36 orders, 11 scored after learning from 25):

| | |
|---|---|
| ERP lines right before review | 81% (95% interval 73–90%) |
| Day-one baseline, nothing learned | 78% (71–87%) |
| Orders fully right | 45% (18–73%) |
| Quantity right where the product was right | 100% |
| Wrong orders flagged for review | 100% |

Every miss was a product that did not resolve. No wrong order went through
unflagged.

## Security fixes to Phase 12

A domain claim changed during its DNS check is no longer verified; the
server-wide `IMAP_*` mailbox serves the demo org only; an inbound body is
refused before it is read when too large; a removed member's web session
stops working at once.

## What is honest about this

- **81% is below the 95% a paid trial would promise**, on invented data with
  11 scored orders. It is a demonstration of the measurement, not a result.
- **No real customer's orders have been run.** Real scans and handwriting
  were not tested; the demo's are generated.
- **Only the generic export layout ships.** MYOB, Xero, Cin7 Core and
  Unleashed layouts could not be confirmed from the vendors' documentation,
  and no file has been imported into a live system.
- **With `EXTRACTION_BACKEND=api`, email text and attachments go to the model
  provider.** Nothing else leaves the machine.
- **Settings, members and audit pages are English only.**
- **Two reviewers approving the same item in the same instant can send it
  twice.**
- **Not run:** the production compose file (validated only), the TLS proxy, a
  real import.
