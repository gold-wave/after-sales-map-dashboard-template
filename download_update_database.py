#!/usr/bin/env python3
"""
Download latest CRM Service Report data and update the ASC/OSC database.

Default behavior:
  - all shops
  - all document statuses
  - latest 3 days
  - import into raw_js_data via asc_osc_etl.py
  - regenerate shop_metrics.json and data/network_map.json

Note: this updates Service Report / JS data. Shortage Apply detail still needs a
Shortage report file placed in data/ before running the ETL.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from project_config import COUNTRY_NAME, TIMEZONE, load_env_file

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
DB_PATH = PROJECT_DIR / "db" / "asc_data.db"
DOWNLOADER_PATH = PROJECT_DIR / "ASC-data-auto_download.py"
NETWORK_MAP_PATH = DATA_DIR / "network_map.json"


def load_downloader() -> Any:
    spec = importlib.util.spec_from_file_location("asc_data_auto_download", DOWNLOADER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load downloader module: {DOWNLOADER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def db_date_status() -> dict[str, Any]:
    if not DB_PATH.is_file():
        return {}
    result: dict[str, Any] = {}
    with sqlite3.connect(DB_PATH) as conn:
        for table, date_col in [
            ("raw_js_data", "Created On"),
            ("raw_shortage_data", "Apply On"),
        ]:
            try:
                row = pd.read_sql_query(
                    f'SELECT COUNT(*) AS n, MIN("{date_col}") AS min_dt, MAX("{date_col}") AS max_dt FROM {table}',
                    conn,
                ).iloc[0]
                result[table] = {
                    "count": int(row["n"] or 0),
                    "min": str(row["min_dt"] or ""),
                    "max": str(row["max_dt"] or ""),
                }
            except Exception:
                result[table] = {"count": 0, "min": "", "max": ""}
    return result


def print_db_status(title: str) -> None:
    status = db_date_status()
    print(f"\n{title}")
    if not status:
        print("  Database not found yet.")
        return
    for table, row in status.items():
        print(f"  {table}: {row['count']:,} rows | {row['min']} -> {row['max']}")


def copy_download_to_data(downloaded_file: Path) -> Path:
    if not downloaded_file.is_file():
        raise FileNotFoundError(f"Downloaded file not found: {downloaded_file}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = DATA_DIR / downloaded_file.name
    if downloaded_file.resolve() != target.resolve():
        shutil.copy2(downloaded_file, target)
    return target


def refresh_network_map() -> None:
    from generate_network_map import DEFAULT_ACTIVE_SHOPS_FILE, build_dataset

    dataset = build_dataset(DEFAULT_ACTIVE_SHOPS_FILE)
    NETWORK_MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    with NETWORK_MAP_PATH.open("w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)
    summary = dataset["summary"]
    print(
        "  network_map.json refreshed: "
        f"{summary['active_shop_count']} active, "
        f"{summary.get('mapped_shop_count', 0)} mapped, "
        f"{summary.get('invalid_coord_count', 0)} invalid coords, "
        f"{summary['closed_shop_count']} closed/history"
    )


def run_update(args: argparse.Namespace) -> None:
    load_env_file()
    downloader = load_downloader()

    extra_env = {
        "DL_DAYS": str(args.days),
        "DL_SHOP_CODE": "",
        "DL_SHOP_ALIAS": f"{COUNTRY_NAME}-all-shops",
        "DL_SHOP_FILTER": "",
        "DL_STATUS_PRESET": args.status,
        "DL_STATUS_ALIAS": {
            "all": "all-status",
            "unfinished": "unfinished",
            "completed": "completed",
            "cancelled": "cancelled",
        }[args.status],
        "DL_WARRANTY": "",
        "DL_SHORTAGE": "",
    }

    if args.shop:
        extra_env["DL_SHOP_CODE"] = args.shop
        extra_env["DL_SHOP_ALIAS"] = args.shop
    if args.manual_login:
        extra_env["DL_MANUAL_LOGIN"] = "1"
        extra_env["DL_HEADED"] = "1"
    if args.headed:
        extra_env["DL_HEADED"] = "1"

    print_db_status("Before update")
    print(
        "\nDownloading Service Report..."
        f"\n  range: latest {args.days} days"
        f"\n  country: {COUNTRY_NAME}"
        f"\n  timezone: {TIMEZONE}"
        f"\n  status: {extra_env['DL_STATUS_ALIAS']}"
        f"\n  shop: {extra_env['DL_SHOP_ALIAS']}"
    )

    if args.search_only:
        extra_env["DL_SEARCH_ONLY"] = "1"
        extra_env["DL_EXPORT_MAX_POLLS"] = str(args.export_max_polls)
    elif args.export_max_polls:
        extra_env["DL_EXPORT_MAX_POLLS"] = str(args.export_max_polls)

    try:
        downloaded = downloader.run_download(extra_env, silent=args.silent_download)
    except getattr(downloader, "NoDataForSelection", RuntimeError) as exc:
        print(f"\nNo CRM rows to download for this selection: {exc}")
        print("\nRefreshing network map dataset without importing new Service Report rows...")
        refresh_network_map()
        return
    downloaded_path = Path(downloaded)
    data_file = copy_download_to_data(downloaded_path)
    print(f"\nDownloaded file staged for ETL:\n  {data_file}")

    print("\nUpdating raw_js_data/raw_shortage_data and shop_metrics.json...")
    import asc_osc_etl

    asc_osc_etl.run_etl()
    print("\nRefreshing network map dataset...")
    refresh_network_map()
    print_db_status("After update")

    if not args.skip_shortage_note:
        print(
            "\nNote: Service Report data is now updated. "
            "If you also need fresh PO/STO/GRN shortage timing, download the "
            "Shortage Apply report and place it in data/ with 'Shortage' in the filename, "
            "then run python asc_osc_etl.py."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Download latest CRM data and update {COUNTRY_NAME} ASC-Data-Show database")
    parser.add_argument("--days", type=int, default=3, help="Download latest N days, default 3")
    parser.add_argument(
        "--status",
        choices=["all", "unfinished", "completed", "cancelled"],
        default="all",
        help="Document status preset, default all",
    )
    parser.add_argument("--shop", help="Optional Shop Code. Omit for all shops.")
    parser.add_argument(
        "--manual-login",
        action="store_true",
        help="Open a visible browser and wait up to 5 minutes for manual CRM login",
    )
    parser.add_argument("--headed", action="store_true", help="Run Playwright with a visible browser window")
    parser.add_argument("--search-only", action="store_true", help="Smoke-test CRM login/search and skip export")
    parser.add_argument("--export-max-polls", type=int, default=0, help="Override CRM export polling attempts")
    parser.add_argument("--silent-download", action="store_true", help="Hide Playwright download logs")
    parser.add_argument("--skip-shortage-note", action="store_true", help="Do not print shortage-report reminder")
    args = parser.parse_args()
    run_update(args)


if __name__ == "__main__":
    main()
