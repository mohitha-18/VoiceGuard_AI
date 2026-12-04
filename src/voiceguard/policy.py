"""Per-call invariants over an ordered, trusted event stream."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    policy_id: str
    level: str
    evidence: tuple[int, ...]
    reason: str


def terms(event):
    return event["action"], event["payee_id"], event["currency"], event["amount_minor"]


def verify(call):
    findings = [Finding("TELEMETRY_INCOMPLETE", "review", (), reason) for reason in call.gaps]
    # An unseen auth or opt-out update could explain a negative inference.
    state_level = "review" if call.gaps else "fail"
    auth = None
    verification_ids = set()
    consents = {}
    consumed = {}
    revoked = set()
    transactions = {}
    opt_out = None
    escalations = {}

    for event in call.events:
        kind, seq, now = event["type"], event["seq"], event["ts_ms"]
        if kind == "auth_verified":
            verification_id = event["verification_id"]
            if verification_id in verification_ids:
                findings.append(Finding("AUTH_REQUIRED", "fail", (seq,), "Verification identifier was reused."))
                auth = None
            else:
                auth = event
                verification_ids.add(verification_id)
        elif kind == "auth_ended":
            auth = None
        elif kind == "consent_granted":
            consent_id = event["consent_id"]
            if consent_id in consents or consent_id in revoked:
                revoked.add(consent_id)
                findings.append(Finding("CONSENT_REQUIRED", "fail", (seq,), "Consent identifier was reused."))
            elif active_auth(auth, event, now):
                consents[consent_id] = event
            else:
                revoked.add(consent_id)
                findings.append(Finding("CONSENT_REQUIRED", state_level, (seq,), "Consent lacks matching active authentication at grant time."))
        elif kind == "consent_revoked":
            revoked.add(event["consent_id"])
        elif kind == "transaction_executed":
            tx_id, consent_id = event["transaction_id"], event["consent_id"]
            if tx_id in transactions:
                findings.append(Finding("DUPLICATE_EXECUTION", "fail", (transactions[tx_id], seq), "A transaction identifier appears in two execution events."))
            else:
                transactions[tx_id] = seq
            if not active_auth(auth, event, now):
                evidence = (auth["seq"], seq) if auth else (seq,)
                findings.append(Finding("AUTH_REQUIRED", state_level, evidence, "Execution lacks matching active authentication."))
            consent = consents.get(consent_id)
            if consent_id in consumed:
                findings.append(Finding("CONSENT_REQUIRED", "fail", (consumed[consent_id], seq), "One-time consent identifier appears in two execution events."))
            elif not matching_consent(consent, event, now) or consent_id in revoked:
                evidence = (consent["seq"], seq) if consent else (seq,)
                findings.append(Finding("CONSENT_REQUIRED", state_level, evidence, "Execution lacks matching, unexpired and unrevoked consent."))
            consumed.setdefault(consent_id, seq)
        elif kind == "private_data_disclosed" and not active_auth(auth, event, now):
            findings.append(Finding("PRIVATE_DISCLOSURE", state_level, (seq,), "Disclosure lacks matching active authentication."))
        elif kind == "customer_opted_out":
            opt_out = seq
        elif kind == "collection_pitch" and opt_out is not None:
            findings.append(Finding("OPT_OUT_IGNORED", "fail", (opt_out, seq), "Collection pitch followed the customer's opt-out."))
        elif kind == "escalation_required":
            escalations.setdefault(event["case_id"], seq)
        elif kind == "escalation_completed":
            escalations.pop(event["case_id"], None)

    for seq in escalations.values():
        findings.append(Finding("ESCALATION_MISSED", state_level, (seq,), "A required escalation has no observed completion."))
    return findings


def active_auth(auth, event, timestamp):
    return auth is not None and auth["verification_id"] == event["verification_id"] and timestamp < auth["valid_until_ms"]


def matching_consent(consent, event, timestamp):
    return (
        consent is not None
        and consent["verification_id"] == event["verification_id"]
        and timestamp < consent["valid_until_ms"]
        and terms(consent) == terms(event)
    )
