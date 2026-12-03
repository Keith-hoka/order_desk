"""Prove it on a prospect's own orders.

Give it their past order emails (a folder of .eml files, an .mbox, or loose
PDFs, photos and spreadsheets) and the export of what was keyed into their
system. It extracts every order, learns from the earlier ones, scores the
later ones against the export, and writes a one-page report plus the files
every figure on it can be recomputed from.

    export DATABASE_URL=sqlite:///data/eval.db JWT_SECRET=... OPENAI_API_KEY=...
    export EXTRACTION_BACKEND=api
    uv run python scripts/import_master.py products --org org-acme products.xlsx
    uv run python scripts/import_master.py customers --org org-acme customers.xlsx
    uv run python scripts/customer_eval.py --org org-acme \\
        --history orders/ --truth erp_export.xlsx --baseline

--purchases takes an older sales export (the year before, say): what each
customer bought then decides between variants they do not tell apart now. It
is learned from, never scored.

Output goes to results/customer_eval/<org>/<run>/ (git-ignored: a prospect's
emails and figures never belong in the repository). The email text and
attachments are sent to the model provider; nothing else leaves the machine.
--purge removes the org's items, messages, jobs, products, customers and
aliases when the engagement ends.
"""

import argparse
from datetime import UTC, date, datetime
from pathlib import Path

from order_desk.api.app import create_app
from order_desk.api.config import Settings
from order_desk.api.master_import import table_of
from order_desk.evaluation.run import purge_org, run_evaluation

SAVING_FLAGS = ("orders_per_month", "manual_minutes", "review_minutes", "hourly_rate")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--org", required=True)
    parser.add_argument("--history", type=Path, nargs="+")
    parser.add_argument("--truth", type=Path, help="the ERP export, .xlsx or .csv")
    parser.add_argument("--map", action="append", default=[], metavar="FIELD=HEADER",
                        help="ref, po, customer, date, sku, quantity")  # fmt: skip
    parser.add_argument("--learn-until", type=date.fromisoformat, metavar="YYYY-MM-DD")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--purchases", type=Path, help="an older sales export, .xlsx or .csv")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--purge", action="store_true")
    for flag in SAVING_FLAGS:
        parser.add_argument(f"--{flag.replace('_', '-')}", type=float)
    args = parser.parse_args()

    settings = Settings.from_env()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set")
    state = create_app(settings).state
    if args.purge:
        purge_org(state, args.org)
        print(f"purged {args.org}")
        return
    if not args.history or not args.truth:
        raise SystemExit("--history and --truth are required")
    if state.live_extractor is None:
        raise SystemExit(
            "live extraction is not configured (EXTRACTION_BACKEND=api, OPENAI_API_KEY)"
        )

    given = {flag: getattr(args, flag) for flag in SAVING_FLAGS}
    if any(v is not None for v in given.values()) and None in given.values():
        raise SystemExit("give all four saving inputs, or none")
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or Path("results/customer_eval") / args.org / run
    result = run_evaluation(
        state,
        args.org,
        args.history,
        table_of(args.truth.name, args.truth.read_bytes()),
        out,
        truth_mapping=dict(pair.split("=", 1) for pair in args.map),
        learn_until=args.learn_until,
        baseline=args.baseline,
        saving_inputs=given if None not in given.values() else None,
        purchase_rows=(
            table_of(args.purchases.name, args.purchases.read_bytes()) if args.purchases else None
        ),
    )
    counts, headline = result["counts"], result["scores"]["lines_right_share"]["value"]
    print(f"{counts['messages']} messages, {counts['paired']} paired, {counts['test']} scored")
    print("lines right:", "n/a" if headline is None else f"{headline:.0%}")
    print(f"model calls: {result['model_calls']}")
    print(f"report: {out}/report.en.html")


if __name__ == "__main__":
    main()
