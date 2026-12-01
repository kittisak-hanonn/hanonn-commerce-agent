"""Run with python -m decision_review --help."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .engine import planning_input
from .store import build, review, tickets


def _load(path):
    def unique_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"Duplicate JSON key {key!r} in {path}")
            obj[key] = value
        return obj

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)


def main(argv=None):
    # Send UTF-8 JSON to a file or another program, including on Windows
    # machines where the user's local text encoding is a legacy code page.
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Check proposed customer decisions against a dated evidence snapshot")
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("planning-input", help="Print only the customer question and allowed decision labels for an external agent")
    planner.add_argument("case", type=Path)
    run = commands.add_parser("build", help="Validate a dated snapshot, queue unresolved questions locally and export HTML")
    run.add_argument("case", type=Path)
    run.add_argument("--proposal", type=Path, help="Use a separate human or model proposal instead of the sample")
    run.add_argument("--out", type=Path, required=True)
    queue = commands.add_parser("tickets", help="Print locally recorded review tickets")
    queue.add_argument("output", type=Path)
    record = commands.add_parser("review", help="Append a private staff note and refresh the offline views")
    record.add_argument("output", type=Path)
    record.add_argument("--ticket", required=True)
    record.add_argument("--state", required=True, choices=["awaiting_evidence", "closed_unconfirmed"])
    record.add_argument("--reviewer", required=True)
    record.add_argument("--note", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "planning-input":
            result = planning_input(_load(args.case))
        elif args.command == "build":
            work = build(_load(args.case), args.out, _load(args.proposal) if args.proposal else None)
            result = {"customer": str(args.out / "customer.html"), "staff": str(args.out / "review.html"), "ticket_count": len(work)}
        elif args.command == "tickets":
            result = tickets(args.output)
        else:
            review(args.output, args.ticket, args.state, args.reviewer, args.note)
            result = {"ticket": args.ticket, "state": args.state}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error, TypeError, KeyError) as exc:
        print(f"decision_review: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
