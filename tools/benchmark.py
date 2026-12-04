"""Measure the full JSONL input-to-output path with optional durable persistence."""

import json
import math
import os
import platform
import random
import sqlite3
import statistics
import tempfile
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from voiceguard.audit import canonical_json
from voiceguard.storage import AuditStore
from voiceguard.stream import audit_stream

from workload import MODES, make_call


def generate(path, count):
    modes = tuple(MODES)
    expected = Counter()
    event_count = 0
    with path.open("w", encoding="utf-8", newline="\n") as target:
        for index in range(count):
            mode = modes[index % len(modes)]
            call = make_call(index, mode, amount=10_000 + index % 990_000, turns=4 + index % 17)
            target.write(canonical_json(call) + "\n")
            expected[MODES[mode]] += 1
            event_count += len(call["events"])
    return expected, event_count


def percentile(sorted_samples, proportion):
    return round(sorted_samples[math.ceil(len(sorted_samples) * proportion) - 1] / 1_000_000, 4)


def measure_run(input_path, output_path, db_path, count, auditor):
    verdicts, persistence = Counter(), Counter()
    # Random selection avoids alignment with the periodic scenario mix.
    sample_indices = set(random.Random(45191).sample(range(count), min(count, 10_000)))
    samples = []
    started = time.perf_counter()
    with ExitStack() as stack:
        source = stack.enter_context(input_path.open("rb"))
        output = stack.enter_context(output_path.open("w", encoding="utf-8", newline="\n"))
        store = stack.enter_context(AuditStore(db_path)) if db_path else None
        records = audit_stream(source, auditor, store)
        for index in range(count):
            sample = index in sample_indices
            if sample:
                record_start = time.perf_counter_ns()
            result = next(records, None)
            if result is None:
                break
            if result["line"] != index + 1:
                raise ValueError("Benchmark observed a missing or out-of-order output record.")
            output.write(canonical_json(result) + "\n")
            if sample:
                samples.append(time.perf_counter_ns() - record_start)
            verdicts[result["verdict"]] += 1
            persistence[result["persistence"]] += 1
        if next(records, None) is not None:
            raise ValueError("Benchmark emitted more reports than input records.")
    elapsed = time.perf_counter() - started
    database_rows = None
    if db_path:
        with ExitStack() as stack:
            db = sqlite3.connect(db_path)
            stack.callback(db.close)
            database_rows = db.execute("SELECT COUNT(*) FROM audits").fetchone()[0]
    observed = sum(verdicts.values())
    if observed != count or verdicts["ERROR"] or (db_path and (database_rows != count or persistence["stored"] != count)):
        raise ValueError("Benchmark cardinality, error, or database uniqueness check failed.")
    samples.sort()
    return {
        "seconds": round(elapsed, 4), "calls_per_second": round(observed / elapsed, 2),
        "reported_calls": observed, "dropped_calls": count - observed, "database_rows": database_rows,
        "report_bytes": output_path.stat().st_size, "error_rate": verdicts["ERROR"] / count,
        "verdicts": dict(verdicts), "persistence": dict(persistence), "latency_samples": len(samples),
        "p50_ms": percentile(samples, 0.50), "p95_ms": percentile(samples, 0.95), "p99_ms": percentile(samples, 0.99),
    }


def measure(count, repetitions, auditor, *, use_database):
    with tempfile.TemporaryDirectory(prefix="voiceguard-") as temporary:
        folder = Path(temporary)
        input_path, output_path = folder / "calls.jsonl", folder / "report.jsonl"
        expected, events = generate(input_path, count)
        runs = []
        for repetition in range(repetitions):
            db_path = folder / f"audit-{repetition}.sqlite3" if use_database else None
            run = measure_run(input_path, output_path, db_path, count, auditor)
            if run["verdicts"] != dict(expected):
                raise ValueError("Observed verdict counts differ from the generated workload oracle.")
            runs.append(run)
            if db_path:
                db_path.unlink()
        return {
            "environment": {"python": platform.python_version(), "platform": platform.platform(),
                            "machine": platform.machine(), "cpu": os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor(),
                            "logical_cpus": os.cpu_count(), "sqlite": sqlite3.sqlite_version},
            "calls_per_run": count, "input_bytes": input_path.stat().st_size, "total_events_per_run": events,
            "mean_events_per_call": round(events / count, 2), "workers": 1, "sqlite_enabled": use_database,
            "latency_sampling": "Uniform records without replacement, seed 45191, up to 10,000 per run.",
            "timing_scope": "Pre-generated local JSONL to buffered local JSONL output; includes validation, policy, encoding and optional SQLite WAL commits. Excludes input generation and post-run counts.",
            "policy_profile": auditor.profile, "runs": runs,
            "median_calls_per_second": round(statistics.median(run["calls_per_second"] for run in runs), 2),
        }
