from __future__ import annotations

import argparse
import concurrent.futures
import sys
import time
from pathlib import Path

from .config import Settings
from .db import (
    connect,
    count_events_for_run,
    create_run,
    fetch_existing_product_urls,
    fetch_stock_decrease_events,
    finish_run,
    init_db,
    latest_run_summary,
    save_error,
    update_run_progress,
    upsert_product,
)
from .exporter import export_products, export_stock_decrease_events
from .scraper import DEFAULT_SITEMAP_URL, SitemapEntry, format_fetch_error, get_sitemap_entries, scrape_product


def cmd_init_db(args: argparse.Namespace, settings: Settings) -> int:
    init_db(args.database_url or settings.database_url)
    print("Postgres schema is ready.")
    return 0


def cmd_sync(args: argparse.Namespace, settings: Settings) -> int:
    database_url = args.database_url or settings.database_url
    sitemap_url = args.sitemap_url
    timeout = args.timeout or settings.request_timeout
    retries = args.retries if args.retries is not None else settings.request_retries
    retry_delay = args.retry_delay if args.retry_delay is not None else settings.retry_delay
    workers = args.workers or settings.workers

    entries = get_sitemap_entries(sitemap_url, timeout=timeout, retries=retries, retry_delay=retry_delay)
    if args.limit:
        entries = entries[: args.limit]
    if args.missing_only:
        existing_urls = fetch_existing_product_urls(database_url)
        before_count = len(entries)
        entries = [entry for entry in entries if entry.url not in existing_urls]
        print(f"Missing-only mode: {len(entries)} of {before_count} URLs are not in DB.", flush=True)

    print(f"Found {len(entries)} product URLs.", flush=True)
    success_count = 0
    error_count = 0
    decrease_events_count = 0

    with connect(database_url) as conn:
        init_db(database_url)
        run_id = create_run(conn, sitemap_url, len(entries))
        conn.commit()

        def load(entry: SitemapEntry):
            return entry, scrape_product(
                entry,
                timeout=timeout,
                delay=args.delay,
                retries=retries,
                retry_delay=retry_delay,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            future_map = {executor.submit(load, entry): entry for entry in entries}
            for index, future in enumerate(concurrent.futures.as_completed(future_map), start=1):
                entry = future_map[future]
                try:
                    _, product = future.result()
                    event = upsert_product(conn, run_id, product)
                    if event:
                        decrease_events_count += 1
                        print(
                            "Stock decreased: "
                            f"{event['title']} "
                            f"{event['previous_quantity']} -> {event['new_quantity']} "
                            f"(-{event['quantity_delta']})",
                            flush=True,
                        )
                    success_count += 1
                except Exception as error:
                    save_error(conn, run_id, entry.url, format_fetch_error(error))
                    error_count += 1

                if index % args.commit_every == 0:
                    update_run_progress(conn, run_id, success_count, error_count)
                    conn.commit()
                    print(
                        f"Processed {index}/{len(entries)}: "
                        f"ok={success_count}, errors={error_count}, decreases={decrease_events_count}",
                        flush=True,
                    )

        status = "finished" if error_count == 0 else "finished_with_errors"
        finish_run(conn, run_id, status, success_count, error_count)
        decrease_events_count = count_events_for_run(conn, run_id)
        conn.commit()

    print(
        f"Sync complete: ok={success_count}, errors={error_count}, stock_decreases={decrease_events_count}",
        flush=True,
    )
    return 0 if error_count == 0 else 2


def cmd_export(args: argparse.Namespace, settings: Settings) -> int:
    output = export_products(
        args.database_url or settings.database_url,
        args.output,
        only_in_stock=args.only_in_stock,
    )
    print(f"Excel file created: {output}")
    return 0


def cmd_summary(args: argparse.Namespace, settings: Settings) -> int:
    summary = latest_run_summary(args.database_url or settings.database_url)
    if not summary:
        print("No parser runs found.")
        return 0
    for key, value in summary.items():
        print(f"{key}: {value}")
    return 0


def cmd_events(args: argparse.Namespace, settings: Settings) -> int:
    events = fetch_stock_decrease_events(args.database_url or settings.database_url, limit=args.limit)
    if not events:
        print("No stock decrease events found.")
        return 0
    for event in events:
        print(
            f"{event['purchase_date']} | -{event['quantity_delta']} | "
            f"{event['previous_quantity']} -> {event['new_quantity']} | "
            f"{event['title']} | {event['url']}"
        )
    return 0


def cmd_export_events(args: argparse.Namespace, settings: Settings) -> int:
    output = export_stock_decrease_events(
        args.database_url or settings.database_url,
        args.output,
        limit=args.limit,
    )
    print(f"Excel file created: {output}")
    return 0


def cmd_watch(args: argparse.Namespace, settings: Settings) -> int:
    interval_seconds = max(60, int(args.interval_minutes * 60))
    print(f"Watching stock decreases every {args.interval_minutes:g} minutes. Press Ctrl+C to stop.")
    while True:
        sync_args = argparse.Namespace(
            database_url=args.database_url,
            sitemap_url=args.sitemap_url,
            timeout=args.timeout,
            retries=args.retries,
            retry_delay=args.retry_delay,
            workers=args.workers,
            limit=args.limit,
            missing_only=args.missing_only,
            delay=args.delay,
            commit_every=args.commit_every,
        )
        code = cmd_sync(sync_args, settings)
        if args.export_events:
            output = export_stock_decrease_events(
                args.database_url or settings.database_url,
                args.export_events,
                limit=args.export_limit,
            )
            print(f"Events exported: {output}")
        print(f"Next check in {interval_seconds} seconds.")
        time.sleep(interval_seconds)
        if code not in (0, 2):
            return code


def cmd_run_all(args: argparse.Namespace, settings: Settings) -> int:
    init_db(args.database_url or settings.database_url)
    sync_args = argparse.Namespace(
        database_url=args.database_url,
        sitemap_url=args.sitemap_url,
        timeout=args.timeout,
        retries=args.retries,
        retry_delay=args.retry_delay,
        workers=args.workers,
        limit=args.limit,
        missing_only=args.missing_only,
        delay=args.delay,
        commit_every=args.commit_every,
    )
    sync_code = cmd_sync(sync_args, settings)
    export_args = argparse.Namespace(
        database_url=args.database_url,
        output=args.output,
        only_in_stock=args.only_in_stock,
    )
    export_code = cmd_export(export_args, settings)
    return sync_code or export_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Parser for insklad-nt.ru products.")
    parser.add_argument("--database-url", help="Postgres connection URL. Overrides DATABASE_URL from .env.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init-db", help="Create or update Postgres tables.")
    init_parser.set_defaults(func=cmd_init_db)

    sync_parser = subparsers.add_parser("sync", help="Scrape products from sitemap and save to Postgres.")
    sync_parser.add_argument("--sitemap-url", default=DEFAULT_SITEMAP_URL)
    sync_parser.add_argument("--workers", type=int)
    sync_parser.add_argument("--timeout", type=float)
    sync_parser.add_argument("--retries", type=int, help="Retry each network request this many times.")
    sync_parser.add_argument("--retry-delay", type=float, help="Base delay between retries in seconds.")
    sync_parser.add_argument("--limit", type=int, help="Scrape only the first N products. Useful for testing.")
    sync_parser.add_argument("--missing-only", action="store_true", help="Scrape only product URLs absent from DB.")
    sync_parser.add_argument("--delay", type=float, default=0.0, help="Delay before each product request in seconds.")
    sync_parser.add_argument("--commit-every", type=int, default=100)
    sync_parser.set_defaults(func=cmd_sync)

    export_parser = subparsers.add_parser("export", help="Export products from Postgres to .xlsx.")
    export_parser.add_argument("--output", default=str(Path("outputs") / "insklad_products.xlsx"))
    export_parser.add_argument("--only-in-stock", action="store_true")
    export_parser.set_defaults(func=cmd_export)

    events_parser = subparsers.add_parser("events", help="Show products whose quantity decreased.")
    events_parser.add_argument("--limit", type=int, default=100)
    events_parser.set_defaults(func=cmd_events)

    export_events_parser = subparsers.add_parser("export-events", help="Export stock decrease events to .xlsx.")
    export_events_parser.add_argument("--output", default=str(Path("outputs") / "insklad_stock_decreases.xlsx"))
    export_events_parser.add_argument("--limit", type=int, default=1000)
    export_events_parser.set_defaults(func=cmd_export_events)

    summary_parser = subparsers.add_parser("summary", help="Show the latest parser run.")
    summary_parser.set_defaults(func=cmd_summary)

    watch_parser = subparsers.add_parser("watch", help="Continuously check stock decreases.")
    watch_parser.add_argument("--sitemap-url", default=DEFAULT_SITEMAP_URL)
    watch_parser.add_argument("--workers", type=int)
    watch_parser.add_argument("--timeout", type=float)
    watch_parser.add_argument("--retries", type=int)
    watch_parser.add_argument("--retry-delay", type=float)
    watch_parser.add_argument("--limit", type=int)
    watch_parser.add_argument("--missing-only", action="store_true", help="Scrape only product URLs absent from DB.")
    watch_parser.add_argument("--delay", type=float, default=0.0)
    watch_parser.add_argument("--commit-every", type=int, default=100)
    watch_parser.add_argument("--interval-minutes", type=float, default=15)
    watch_parser.add_argument("--export-events", help="Optional .xlsx path to refresh after every check.")
    watch_parser.add_argument("--export-limit", type=int, default=1000)
    watch_parser.set_defaults(func=cmd_watch)

    all_parser = subparsers.add_parser("run-all", help="Initialize DB, scrape products, then export Excel.")
    all_parser.add_argument("--sitemap-url", default=DEFAULT_SITEMAP_URL)
    all_parser.add_argument("--workers", type=int)
    all_parser.add_argument("--timeout", type=float)
    all_parser.add_argument("--retries", type=int)
    all_parser.add_argument("--retry-delay", type=float)
    all_parser.add_argument("--limit", type=int)
    all_parser.add_argument("--missing-only", action="store_true")
    all_parser.add_argument("--delay", type=float, default=0.0)
    all_parser.add_argument("--commit-every", type=int, default=100)
    all_parser.add_argument("--output", default=str(Path("outputs") / "insklad_products.xlsx"))
    all_parser.add_argument("--only-in-stock", action="store_true")
    all_parser.set_defaults(func=cmd_run_all)

    return parser


def main(argv: list[str] | None = None) -> int:
    settings = Settings.from_env()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args, settings)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
