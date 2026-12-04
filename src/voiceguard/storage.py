"""Persist one audit per call and version using a transactional uniqueness constraint."""

import hashlib
import json
import sqlite3
from contextlib import closing

from .audit import canonical_json


class AuditStore:
    def __init__(self, path):
        self.connection = sqlite3.connect(path, timeout=10)
        with closing(self.connection.execute("PRAGMA journal_mode=WAL")):
            pass
        with self.connection:
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS audits (
                    call_id TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    report TEXT NOT NULL,
                    PRIMARY KEY (call_id, profile)
                ) WITHOUT ROWID
            """)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.connection.close()

    def save(self, raw, result):
        input_hash = hashlib.sha256(canonical_json(raw).encode()).hexdigest()
        key = result["call_id"], result["profile"]
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO audits VALUES (?, ?, ?, ?) ON CONFLICT(call_id, profile) DO NOTHING",
                (*key, input_hash, canonical_json(result)),
            )
            if cursor.rowcount == 1:
                return result, "stored"
            existing_hash, report = self.connection.execute(
                "SELECT input_hash, report FROM audits WHERE call_id=? AND profile=?", key
            ).fetchone()
            if existing_hash == input_hash:
                return json.loads(report), "replayed"
            return None, "conflict"
