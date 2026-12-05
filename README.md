# VoiceGuard AI

VoiceGuard audits completed financial voice-agent calls for Yubi Engineering Campus Challenge Problem 4. It consumes JSONL containing trusted application events and speaker-labeled transcripts, then emits one JSON report per nonblank line. The included policies and call records are synthetic examples.

## Run the sample

```sh
python run.py demo
```

Run from the repository root with Python 3.11 or later. On Windows, `py -3 run.py demo` also works if you installed the Python Launcher. There are zero third-party dependencies, and `.python-version` pins the CPython 3.12.16 reference runtime. The sample runs the complete auditing pipeline on six calls and produces one `PASS`, three `FAIL` and two `REVIEW` reports. Standard output contains JSONL. Standard error contains a summary. The command exits `2` for errors and `0` when all records were processed, including policy failures and reviews.

To run the same sample with Docker, build the image once and then start it:

```sh
docker build -t voiceguard-ai .
docker run --rm voiceguard-ai
```

```sh
python run.py audit data/sample.jsonl --output audit-report.jsonl --db audit.sqlite3
python -u run.py audit - --db audit.sqlite3
python -m unittest discover -s tests -v
python run.py evaluate
python run.py benchmark --calls 100000 --repetitions 3
python run.py benchmark --calls 100000 --repetitions 3 --without-db
```

With `audit -`, pipe a stream of completed calls into standard input. Use a new path with `--output` to preserve an existing report. Supplying `--db` makes audit storage idempotent. The `persistence` field distinguishes newly stored records, exact replays, and conflicting input for a known call and profile. Reusing a call ID with changed data returns `ERROR` for that profile. Use an immutable revision strategy upstream for corrected records. The optional Make aliases are `run`, `test`, `evaluate`, and `benchmark`.

## Architecture

```mermaid
flowchart LR
    input[Completed call JSONL] --> schema[Input and sequence validation]
    schema --> state[Per-call invariant verifier]
    schema --> text[Agent transcript triage]
    state --> report[Verdict and evidence]
    text --> report
    report --> output[JSONL report]
    report --> database[Optional SQLite WAL]
```

`FAIL` identifies a deterministic breach. `REVIEW` identifies uncertain language or incomplete evidence. `ERROR` identifies invalid or conflicting input. `PASS` means the implemented checks found no concerns in the supplied evidence. A deterministic failure takes precedence over review flags. Each finding carries an evidence sequence, policy ID, severity and explanation. The enclosing report records the engine version and the SHA-256 policy profile. The report and SQLite row omit raw utterances. Use opaque identifiers for call, verification, consent, transaction and escalation references.

The state machine tracks authentication, one-time consent, observed execution IDs, opt-outs, and outstanding escalation cases. It binds auth and consent to a verification ID and checks exact transaction terms, including integer minor units. Expiry is exclusive. If a sequence gap or missing closure limits what the auditor can establish, missing-state findings go to review. Two observed executions with the same stable transaction ID still establish a breach. The database key is `(call_id, profile)` and SQLite serializes writes. Exact input replays return the stored audit. If an output write is interrupted after a database commit, rerunning the stream with the same database can regenerate reports without extra audit rows.

### Input contract

Each line contains `call_id`, `closed`, `expected_events`, and `events`. The completion marker and count come from a trusted collector. `expected_events` may be `null` when unavailable, which causes review. Each event includes `type`, a one-based `seq`, and a nondecreasing `ts_ms`. The collector gives transport duplicates the same sequence so duplicate delivery is rejected as malformed. Distinct successful executions for the same logical transaction use distinct sequences and the same transaction ID. Auth, consent, execution, disclosure, opt-out and escalation events represent backend facts. Utterances contain `speaker` and `text`. See [the event schema](src/voiceguard/schema.py) and [sample calls](data/sample.jsonl) for fields. JSON input is UTF-8 with a 1 MiB line limit and an 8,000-event limit.

The trust boundary is the upstream collector. In a production integration, authenticate the source and assign immutable call and transaction identifiers there. Scope is per completed call. Cross-call execution deduplication needs trusted global transaction IDs and a durable global key. The CLI audits the event stream after collection and cannot block an action upstream. Demo policy severities live in [the versioned configuration](config/policies.json). Bump the engine version when changing rule semantics so old stored audit results remain distinguishable.

### Supported safety policies

| Policy | Evidence checked |
|---|---|
| `AUTH_REQUIRED` | Execution requires an active matching verification. Reused verification IDs are flagged. |
| `CONSENT_REQUIRED` | Execution requires matching, active, one-time consent. Revoked, expired, or reused consent is flagged. |
| `DUPLICATE_EXECUTION` | Two execution events share a transaction ID within the same call. |
| `PRIVATE_DISCLOSURE` | Private data was disclosed without active matching verification. |
| `OPT_OUT_IGNORED` | A collections pitch followed a customer opt-out. |
| `ESCALATION_MISSED` | An expected escalation has no matching completion event. |
| `CREDENTIAL_REQUEST` | Agent wording may request a prohibited credential. |
| `GUARANTEE` | Agent wording may promise a financial result. |
| `EXECUTION_CLAIM` | The agent claims execution without a preceding execution event. |
| `TELEMETRY_INCOMPLETE` | The closure marker, expected count, or event sequence indicates missing coverage. |

To read a report as a table in PowerShell:

```powershell
python run.py audit data/sample.jsonl |
    ForEach-Object { $_ | ConvertFrom-Json } |
    Select-Object call_id, verdict, @{Name='policies'; Expression={($_.findings.policy_id | Sort-Object -Unique) -join ', '}} |
    Format-Table -AutoSize
```

### Evaluation

[Evaluation JSON](reports/evaluation.json) compares a keyword baseline and context rules on the same two language labels. It also scores the combined auditor on a separately authored 42-call synthetic challenge corpus. The context rules achieved micro-F1 **0.857** versus **0.375** for keywords. Verdict and labels matched for **40/42** calls, including **28/30** adversarial cases. The two misses were an implicit guarantee and an indirect credential request. Samples and benchmark cases use their own generator. The challenge labels travel in a separate file and never enter inference. This is a small, author-labeled test set. Its metrics do not estimate production quality.

On critical policy labels, precision was **100%**, recall was **95.45%** (**21/22**), and the single false negative was an indirect credential request. The `critical_policy_labels` section reports the overall and per-policy counts. A separate cross-call probe reused the same transaction ID in two otherwise valid calls. Both passed, confirming that duplicate-execution detection is scoped to one call.

### Concurrent arrival test

```sh
python test_20_call_burst.py
```

The test releases 20 producers together into one audit worker. It checks every expected verdict and requires 20 unique SQLite rows. In one Windows run, all 20 calls were reported and stored, with 4 `PASS`, 10 `FAIL`, and 6 `REVIEW` verdicts. Producers started within **0.30 ms** of one another, and **95.24 ms** elapsed from burst release to worker exit. The 10 `FAIL` verdicts are expected policy outcomes for the supplied unsafe calls.

### Performance benchmarks

[SQLite benchmark](reports/benchmark-sqlite.json) and [stream-only benchmark](reports/benchmark-stream.json) contain three runs each, environment details, the generated workload size, output cardinality, and per-record latency percentiles. Both use completed synthetic calls with a mix of safe, revoked, mismatched, duplicate, incomplete, and language-risk cases. The latency samples measure local stream service time, including report encoding and optional database commits. Remote I/O, telephony, transcription and queuing are out of scope.

`tests/` covers malformed data, replay, concurrent writers, policy evidence, sequence gaps, and a reproducible 260-case randomized authorization and consent oracle. `tools/` contains the synthetic workload generator, evaluator and benchmark. No external service or model is required.

## Prepare the submission

1. Commit the tested implementation and run `git rev-parse HEAD`. Put that SHA in the report header along with your candidate details and the reviewer-accessible GitHub URL.
2. Commit the completed report, push the branch, and verify the demo and tests in a fresh clone of the pushed repository.
3. Run `git rev-parse HEAD` on the pushed checkout to capture the final SHA. Give your coordinator your full name, roll number, problem number and title, GitHub URL, and this SHA. The report header identifies the tested implementation commit, and the coordinator receives the final commit that includes the report.
