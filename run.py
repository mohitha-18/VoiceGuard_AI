"""Dependency-free command line entry point from a repository checkout."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import ExitStack
from pathlib import Path


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from voiceguard.audit import Auditor, canonical_json
from voiceguard.storage import AuditStore
from voiceguard.stream import audit_stream


def run_audit(source, output, auditor, database):
    counts = Counter()
    with ExitStack() as stack:
        stream = sys.stdin.buffer if source == "-" else stack.enter_context(open(source, "rb"))
        target = sys.stdout if output == "-" else stack.enter_context(open(output, "x", encoding="utf-8", newline="\n"))
        store = stack.enter_context(AuditStore(database)) if database else None
        for item in audit_stream(stream, auditor, store):
            print(canonical_json(item), file=target)
            counts[item["verdict"]] += 1
    print(json.dumps({"calls": sum(counts.values()), "verdicts": counts}, sort_keys=True), file=sys.stderr)
    return 2 if counts["ERROR"] else 0


def main():
    parser = argparse.ArgumentParser(description="Audit completed financial voice-agent call telemetry.")
    parser.add_argument("--policy", type=Path, default=ROOT / "config" / "policies.json")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Audit the bundled sample and write JSONL to stdout.")
    audit = commands.add_parser("audit", help="Audit a JSONL file or stdin.")
    audit.add_argument("input", help="Input JSONL path or - for stdin.")
    audit.add_argument("--output", default="-", help="New report file or - for stdout.")
    audit.add_argument("--db", help="Optional persistent SQLite database path.")
    evaluate = commands.add_parser("evaluate", help="Evaluate against an independently authored synthetic challenge set.")
    evaluate.add_argument("--input", type=Path, default=ROOT / "data" / "challenge.jsonl")
    evaluate.add_argument("--labels", type=Path, default=ROOT / "data" / "challenge-labels.json")
    benchmark = commands.add_parser("benchmark", help="Generate and audit a repeatable synthetic JSONL workload.")
    benchmark.add_argument("--calls", type=int, default=100_000)
    benchmark.add_argument("--repetitions", type=int, default=3)
    benchmark.add_argument("--without-db", action="store_true", help="Measure only streaming and report writing.")
    args = parser.parse_args()
    if args.command == "benchmark" and (args.calls < 1 or args.repetitions < 1):
        parser.error("--calls and --repetitions must be positive")

    try:
        auditor = Auditor(args.policy)
        if args.command == "demo":
            return run_audit(ROOT / "data" / "sample.jsonl", "-", auditor, None)
        if args.command == "audit":
            return run_audit(args.input, args.output, auditor, args.db)
        sys.path.insert(0, str(ROOT / "tools"))
        if args.command == "evaluate":
            from evaluate import evaluate_corpus

            report = evaluate_corpus(args.input, args.labels, auditor)
        else:
            from benchmark import measure

            report = measure(args.calls, args.repetitions, auditor, use_database=not args.without_db)
        print(json.dumps(report, sort_keys=True, indent=2))
        return 0
    except (OSError, sqlite3.Error, ValueError, KeyError) as error:
        print(f"VoiceGuard stopped: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
