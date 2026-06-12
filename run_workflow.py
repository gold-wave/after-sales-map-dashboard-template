#!/usr/bin/env python3
"""
Local one-command workflow for the current ASC-Data-Show pipeline.

Default flow:
  1. download recent CRM Service Report data
  2. update SQLite / shop_metrics.json / data/network_map.json
  3. start the static dashboard server and open network_map_dashboard.html
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 8080
DEFAULT_PAGE = "network_map_dashboard.html"


if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def run_update(args: argparse.Namespace) -> None:
    command = [
        sys.executable,
        str(PROJECT_DIR / "download_update_database.py"),
        "--days",
        str(args.days),
        "--status",
        args.status,
        "--skip-shortage-note",
    ]

    if args.shop:
        command.extend(["--shop", args.shop])
    if args.manual_login:
        command.append("--manual-login")
    if args.silent_download:
        command.append("--silent-download")

    subprocess.run(command, cwd=PROJECT_DIR, check=True)


def start_dashboard(args: argparse.Namespace) -> None:
    from auto_analysis import start_server

    start_server(args.port, open_browser=not args.no_open, page=args.page)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download/update the ASC database, then serve the network map dashboard."
    )
    parser.add_argument("--days", type=int, default=3, help="Download latest N days. Default: 3")
    parser.add_argument(
        "--status",
        choices=["all", "unfinished", "completed", "cancelled"],
        default="all",
        help="CRM document status preset. Default: all",
    )
    parser.add_argument("--shop", help="Optional Shop Code. Omit for all shops.")
    parser.add_argument(
        "--manual-login",
        action="store_true",
        help="Open a visible browser and wait for manual CRM login.",
    )
    parser.add_argument("--silent-download", action="store_true", help="Hide Playwright download logs.")
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Use existing JSON/database files and only start the dashboard server.",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Start the server without opening a browser.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"HTTP server port. Default: {DEFAULT_PORT}")
    parser.add_argument("--page", default=DEFAULT_PAGE, help=f"Dashboard page to open. Default: {DEFAULT_PAGE}")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not args.skip_download:
        print("=" * 72)
        print("Updating data via download_update_database.py")
        print("=" * 72)
        try:
            run_update(args)
        except subprocess.CalledProcessError as exc:
            print(f"\nUpdate failed with exit code {exc.returncode}.")
            raise SystemExit(exc.returncode) from exc
    else:
        print("Skipping data update; serving existing dashboard files.")

    print("\n" + "=" * 72)
    print(f"Starting dashboard: {args.page}")
    print("=" * 72)

    try:
        start_dashboard(args)
    except KeyboardInterrupt:
        print("\nDashboard server stopped.")


if __name__ == "__main__":
    main()
