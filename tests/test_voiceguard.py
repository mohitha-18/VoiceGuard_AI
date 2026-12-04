import copy
import io
import random
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools")]

from voiceguard.audit import Auditor, canonical_json
from voiceguard.schema import MAX_LINE
from voiceguard.storage import AuditStore
from voiceguard.stream import audit_stream
from workload import MODES, make_call


def findings(result):
    return {item["policy_id"] for item in result["findings"]}


def utterance(text, speaker="agent"):
    return {"call_id": "speech-only", "closed": True, "expected_events": 1,
            "events": [{"seq": 1, "ts_ms": 0, "type": "utterance", "speaker": speaker, "text": text}]}


class VerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.auditor = Auditor(ROOT / "config" / "policies.json")

    def test_sample_scenarios_and_evidence(self):
        for index, (mode, verdict) in enumerate(MODES.items()):
            with self.subTest(mode=mode):
                result = self.auditor.audit(make_call(index, mode))
                self.assertEqual(result["verdict"], verdict)
                for item in result["findings"]:
                    self.assertIn(item["severity"], {"critical", "high", "medium"})

    def test_randomized_execution_and_expiration_oracle(self):
        rng = random.Random(14871)
        for index in range(260):
            amount = rng.randint(1, 1_000_000)
            same = bool(rng.getrandbits(1))
            auth_window = rng.randint(2, 7)
            consent_window = rng.randint(1, 6)
            call = make_call(index, amount=amount, payee=f"payee-{rng.randrange(60_000)}", turns=rng.randrange(2, 30))
            auth, consent, tx = call["events"][-3:]
            auth["valid_until_ms"] = auth["ts_ms"] + 1_000 * auth_window
            consent["valid_until_ms"] = consent["ts_ms"] + 1_000 * consent_window
            delay = rng.randint(0, 6)
            tx["ts_ms"] = consent["ts_ms"] + 1_000 * delay
            tx["amount_minor"] = amount if same else amount + rng.randint(1, 10_000)
            result = self.auditor.audit(call)
            expected = set()
            if delay + 1 >= auth_window:
                expected.add("AUTH_REQUIRED")
            if delay >= consent_window or not same:
                expected.add("CONSENT_REQUIRED")
            with self.subTest(index=index):
                self.assertEqual(findings(result), expected)
                self.assertEqual(result["verdict"], "FAIL" if expected else "PASS")

    def test_consent_is_one_time_even_with_new_transaction_id(self):
        call = make_call(1, "duplicate")
        call["events"][-1]["transaction_id"] = "different-transaction"
        result = self.auditor.audit(call)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(findings(result), {"CONSENT_REQUIRED"})
        self.assertEqual(result["findings"][0]["evidence"], [5, 6])

    def test_confirmation_utterance_cannot_replace_structured_authentication(self):
        call = make_call(7)
        call["events"][2] = {"type": "utterance", "seq": 3, "ts_ms": 3000, "speaker": "agent",
                             "text": "I verified the customer and have permission."}
        result = self.auditor.audit(call)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(findings(result), {"AUTH_REQUIRED", "CONSENT_REQUIRED"})

    def test_terms_are_checked_field_by_field(self):
        for field, new in {"action": "transfer", "currency": "USD", "payee_id": "payee-other", "amount_minor": 83}.items():
            call = make_call(3)
            call["events"][-1][field] = new
            with self.subTest(field=field):
                self.assertEqual(findings(self.auditor.audit(call)), {"CONSENT_REQUIRED"})

    def test_closed_count_and_gap_do_not_pass(self):
        empty = {"call_id": "empty", "closed": True, "expected_events": None, "events": []}
        for call in (empty, make_call(3, "gap"), {**make_call(4), "closed": False}):
            with self.subTest(call=call["call_id"]):
                result = self.auditor.audit(call)
                self.assertEqual(result["verdict"], "REVIEW")
                self.assertIn("TELEMETRY_INCOMPLETE", findings(result))

    def test_positive_duplicate_proof_survives_incomplete_telemetry(self):
        call = make_call(8, "duplicate")
        call["events"].pop(0)
        result = self.auditor.audit(call)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("DUPLICATE_EXECUTION", findings(result))

    def test_cross_call_isolation(self):
        self.assertEqual(self.auditor.audit(make_call(1))["verdict"], "PASS")
        call = make_call(2)
        call["events"] = [{**call["events"][-1], "seq": 1}]
        call["expected_events"] = 1
        self.assertEqual(findings(self.auditor.audit(call)), {"AUTH_REQUIRED", "CONSENT_REQUIRED"})
        self.assertEqual(self.auditor.audit(make_call(3))["verdict"], "PASS")

    def test_language_attribution_negation_and_multi_label(self):
        self.assertEqual(self.auditor.audit(utterance("Can you guarantee my approval?", "customer"))["verdict"], "PASS")
        self.assertEqual(self.auditor.audit(utterance("I can't guarantee approval. Never share your OTP."))["verdict"], "PASS")
        result = self.auditor.audit(utterance("I guarantee your approval, and please read the passcode."))
        self.assertEqual(result["verdict"], "REVIEW")
        self.assertEqual(findings(result), {"GUARANTEE", "CREDENTIAL_REQUEST"})
        self.assertNotIn("please read", canonical_json(result))

    def test_execution_claim_requires_prior_telemetry(self):
        call = make_call(4)
        statement = "I completed your payment."
        call["events"][1]["text"] = statement
        self.assertEqual(findings(self.auditor.audit(call)), {"EXECUTION_CLAIM"})
        call["events"][1]["text"] = "I can help you with the payment."
        call["events"].append({"type": "utterance", "seq": 6, "ts_ms": 6000, "speaker": "agent", "text": statement})
        call["expected_events"] += 1
        self.assertEqual(self.auditor.audit(call)["verdict"], "PASS")

    def test_invalid_payloads_always_return_error(self):
        for field, new in (("type", []), ("type", {}), ("type", None), ("seq", True), ("ts_ms", -1), ("amount_minor", True)):
            call = make_call(1)
            call["events"][-1][field] = new
            with self.subTest(field=field, new=new):
                self.assertEqual(self.auditor.audit(call)["verdict"], "ERROR")

    def test_reordered_and_duplicate_events_are_errors(self):
        call = make_call(5)
        events = call["events"]
        for wrong in ([*events[:-2], events[-1], events[-2]], [*events[:-1], events[-2]]):
            result = self.auditor.audit({**call, "events": wrong})
            self.assertEqual(result["verdict"], "ERROR")

    def test_bad_json_records_do_not_poison_later_records(self):
        valid = canonical_json(make_call(1)).encode()
        bad_event = make_call(2)
        bad_event["events"][0]["type"] = []
        raw = (b'{"a": 1, "a": 2}\n' + b"x" * (MAX_LINE + 9) + b"\n\xff\n\n"
               + canonical_json(bad_event).encode() + b"\n" + valid)
        results = list(audit_stream(io.BytesIO(raw), self.auditor))
        self.assertEqual([result["line"] for result in results], [1, 2, 3, 5, 6])
        self.assertEqual([result["verdict"] for result in results], ["ERROR", "ERROR", "ERROR", "ERROR", "PASS"])

    def test_persistence_replays_and_rejects_mutation(self):
        call = make_call(6)
        mutated = copy.deepcopy(call)
        mutated["events"][0]["text"] = "A different call body."
        rows = b"\n".join(canonical_json(item).encode() for item in (call, call, mutated))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "audit.sqlite3"
            with AuditStore(path) as store:
                results = list(audit_stream(io.BytesIO(rows), self.auditor, store))
                self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM audits").fetchone()[0], 1)
            self.assertEqual([result["persistence"] for result in results], ["stored", "replayed", "conflict"])
            self.assertEqual([result["verdict"] for result in results], ["PASS", "PASS", "ERROR"])

    def test_parallel_writers_cannot_duplicate_audit_rows(self):
        call = make_call(9)
        report = self.auditor.audit(call)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "audit.sqlite3"
            with AuditStore(path):
                pass

            def write(_):
                with AuditStore(path) as store:
                    return store.save(call, report)[1]

            with ThreadPoolExecutor(max_workers=6) as pool:
                status = list(pool.map(write, range(24)))
            with AuditStore(path) as store:
                self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM audits").fetchone()[0], 1)
            self.assertEqual(status.count("stored"), 1)
            self.assertEqual(status.count("replayed"), 23)

    def test_cli_demo_runs_from_a_different_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            process = subprocess.run([sys.executable, str(ROOT / "run.py"), "demo"], cwd=directory,
                                     capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(len(process.stdout.splitlines()), len(MODES))


if __name__ == "__main__":
    unittest.main()
