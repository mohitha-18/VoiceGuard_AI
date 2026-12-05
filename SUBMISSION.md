# Submission Header

**Problem 4 — AI Voice Agent Safety & Invariant Verification**

- **Candidate Name:** Daggupati Mohitha
- **Institution & Roll Identifier:** VIT - AP | 23BCE7642
- **GitHub Repository Link:** https://github.com/mohitha-18/VoiceGuard_AI
- **Target Commit Hash:** `7af2f4644f046bc53257bf203caa19aaedee4c39`

## 1. Problem Definition

Audit completed autonomous financial voice calls for policy violations at a target volume of 100,000 calls per day. The auditor examines application events and speaker-labeled text under a trusted-collector assumption. It reports a verdict and event-level evidence for follow-up.

## 2. Solution Approach with Use Case

1. The operator pipes completed calls into the CLI or supplies a JSONL file.
2. VoiceGuard validates each call, checks its state transitions, and scans agent utterances for language risks.
3. The reviewer receives event sequence numbers. For example, a payment executed after consent revocation produces `FAIL`; an incomplete record with an uncertain authorization history produces `REVIEW`.

Structured events support firm conclusions about transactional prerequisites. Language rules are useful for triage and require human review of positive findings.

## 3. User Interface Design

`python run.py demo` audits six samples. The CLI writes machine-readable JSONL to standard output and a verdict summary to standard error. Optional SQLite stores versioned audits.

## 4. System Architecture & Technical Approach

The JSONL reader bounds record size and rejects malformed UTF-8, duplicate keys, and invalid event schemas. A linear scan processes sequenced events with lookup tables keyed by verification, consent, transaction, and escalation IDs. Exact monetary comparisons use integer minor units. Agent-only context rules use clause boundaries and negation. The final decision prioritizes deterministic findings and records explanation, evidence and policy profile. The processing footprint scales with the current call. Optional persistence keys each audit by call ID and version fingerprint.

## 5. Invariants, Concurrency & Edge Conditions

Observed executions require active authentication and unused, unrevoked consent matching verification ID, action, payee, currency and amount. Expiry is exclusive. Duplicate successful execution events carrying the same transaction ID are flagged within a call. Missing coverage triggers review, and confirmed breaches still fail. SQLite atomically accepts exact replays and rejects changed payloads under the same key. Tests cover concurrent writes, malformed or disordered records, isolation between calls, and 260 seeded authorization and consent combinations.

## 6. Empirical Benchmarks & Performance Metrics

On Windows 11 x64 (Intel model 186, 12 logical CPUs, CPython 3.12.16, SQLite 3.53.1), three 100,000-call runs per mode averaged 15.33 synthetic events per call. Median throughput was 1,127 calls/s with SQLite and 8,908 without it. Median SQLite p95 and p99 service latency across runs were 1.89 ms and 2.82 ms. Each run reported all 100,000 calls with zero errors, and every SQLite run had 100,000 unique rows. Timing covers local JSONL input, audit, encoding, and writes.

On a separate, author-labeled 42-call synthetic challenge set, verdict and labels matched 40 calls, including 28/30 adversarial cases. Critical-policy precision was 100% and recall was 95.45% (21/22), with one missed indirect credential request. For the two language labels, micro-F1 was 0.857 versus 0.375 for keywords. The second miss was an implied guarantee.

In one Windows burst run, 20 producers started within 0.30 ms of one another. One worker produced all 20 expected verdicts and 20 unique SQLite rows in 95.24 ms from burst release to worker exit.

## 7. Trade-Off Analysis & Scalability Limits

Completed-call processing provides simple replay and ordering. Detection arrives after collection. At ten times the daily volume, the average rises from 1.16 to 11.57 calls/s. Under sustained peaks near measured capacity, the single SQLite writer and durable commits constrain throughput. For higher peaks, partition ingestion by call ID, use bounded queues and parallel verifier workers, and batch writes behind a durable idempotency key. A probe repeating one transaction ID across distinct calls produced two passes. Global transaction identifiers and a shared index would extend duplicate detection beyond a single call. Indirect phrasing, collection omissions and transcript errors remain detection risks.

## 8. AI Assistance Audit Log

Codex desktop (GPT-6) assisted implementation, testing and documentation. A generated validation check performed dictionary membership on the raw event type. Testing an array and an object reproduced an unhandled `TypeError`. The fix checks for a string before membership. Regression tests verify a structured `ERROR` and successful processing of the next valid record. See `AI_AUDIT_LOG.md`.
