"""CLI entrypoint for maintenance tasks (prune, etc.)."""

import argparse
import asyncio
import sys

from src import db
from src.metrics import METRICS_RETENTION_DAYS, prune_requests_older_than


async def _prune(days: int) -> None:
    await db.init()
    try:
        deleted = await prune_requests_older_than(days)
        print(f"Pruned {deleted} rows older than {days} days")
    finally:
        await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="src.maintenance", description="LLM Routing Proxy maintenance tasks")
    sub = parser.add_subparsers(dest="command")

    prune_parser = sub.add_parser("prune", help="Delete request rows older than N days")
    prune_parser.add_argument("--days", type=int, default=METRICS_RETENTION_DAYS, help=f"Age threshold (default: {METRICS_RETENTION_DAYS})")

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(1)

    if args.command == "prune":
        asyncio.run(_prune(args.days))


if __name__ == "__main__":
    main()
