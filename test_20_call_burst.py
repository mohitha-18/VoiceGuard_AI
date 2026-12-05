"""Test a burst of 20 completed calls against one VoiceGuard worker."""

import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path


CALL_COUNT = 20


def send_calls(audit, calls):
    gate = threading.Barrier(CALL_COUNT + 1, timeout=10)
    pipe_lock = threading.Lock()

    def send(call):
        line = (json.dumps(call, separators=(",", ":")) + "\n").encode("utf-8")
        gate.wait()
        attempt_time = time.perf_counter()
        # Keep each JSONL record intact when producers share one input pipe.
        with pipe_lock:
            audit.stdin.write(line)
            audit.stdin.flush()
        return attempt_time

    with ThreadPoolExecutor(max_workers=CALL_COUNT) as pool:
        pending = [pool.submit(send, call) for call in calls]
        started = time.perf_counter()
        gate.wait()
        attempts = [future.result() for future in pending]
    return started, (max(attempts) - min(attempts)) * 1_000


def run(repo):
    sys.path.insert(0, str(repo / "tools"))
    from workload import MODES, make_call

    modes = tuple(MODES)
    calls = [make_call(index, modes[index % len(modes)], amount=25_000 + index) for index in range(CALL_COUNT)]
    expected = {call["call_id"]: MODES[modes[index % len(modes)]] for index, call in enumerate(calls)}

    with tempfile.TemporaryDirectory(prefix="voiceguard-burst-") as directory:
        database = Path(directory) / "audit.sqlite3"
        report = Path(directory) / "report.jsonl"
        diagnostics = Path(directory) / "stderr.txt"
        command = [sys.executable, "-u", str(repo / "run.py"), "audit", "-", "--db", str(database), "--output", str(report)]
        with diagnostics.open("wb") as stderr, subprocess.Popen(command, cwd=repo, stdin=subprocess.PIPE, stderr=stderr) as audit:
            try:
                started, producer_span_ms = send_calls(audit, calls)
                audit.stdin.close()
                exit_code = audit.wait(timeout=30)
            except BaseException:
                audit.kill()
                raise
            elapsed_ms = (time.perf_counter() - started) * 1_000
        if exit_code != 0:
            raise RuntimeError(diagnostics.read_text(encoding="utf-8", errors="replace"))

        results = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()]
        actual = {row["call_id"]: row["verdict"] for row in results}
        with closing(sqlite3.connect(database)) as connection:
            stored = dict(connection.execute("SELECT call_id, report FROM audits"))
        stored_verdicts = {call_id: json.loads(value)["verdict"] for call_id, value in stored.items()}
        if (len(results) != CALL_COUNT or actual != expected or stored_verdicts != expected
                or any(row["persistence"] != "stored" for row in results)):
            raise RuntimeError("Burst failed: missing or duplicate calls, incorrect verdicts, or a persistence error.")

    return {
        "status": "PASS",
        "concurrent_producers": CALL_COUNT,
        "audit_workers": 1,
        "reported_calls": len(results),
        "unique_sqlite_rows": len(stored),
        "verdicts": dict(Counter(actual.values())),
        "producer_start_span_ms": round(producer_span_ms, 2),
        "burst_to_worker_exit_ms": round(elapsed_ms, 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", nargs="?", default=".", type=Path, help="VoiceGuard repository folder (default: current directory)")
    args = parser.parse_args()
    repo = args.repo.resolve()
    if not (repo / "run.py").is_file():
        parser.error("Run from the VoiceGuard folder containing run.py or pass its path.")
    print(json.dumps(run(repo), indent=2))
