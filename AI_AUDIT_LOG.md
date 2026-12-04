# AI assistance audit log

## Codex desktop, GPT-6

Codex helped implement the event verifier, transcript heuristic, JSONL pipeline, tests, benchmarks, and report. The code and measurements were exercised locally with the bundled CPython runtime.

The first generated schema checked `kind not in EVENT_FIELDS` right after reading the JSON `type` field. `test_invalid_payloads_always_return_error` showed that a list or object in that field raised `TypeError: unhashable type` before a controlled error could be returned. This could stop a stream before subsequent calls were audited. The fix verifies that `type` is a string before dictionary membership. The malformed inputs now return a structured `ERROR`. `test_bad_json_records_do_not_poison_later_records` sends the invalid event through the streaming entry point and verifies that a later valid call still receives `PASS`.
