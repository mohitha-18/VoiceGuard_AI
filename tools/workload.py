"""Generate synthetic records with no customer data or external dependencies."""


MODES = {"safe": "PASS", "revoked": "FAIL", "mismatch": "FAIL", "duplicate": "FAIL", "gap": "REVIEW", "credential": "REVIEW"}


def make_call(number, mode="safe", *, amount=25_000, payee="demo-beneficiary", turns=2):
    def event(kind, **fields):
        seq = len(events) + 1
        events.append({"seq": seq, "ts_ms": 1_000 * seq, "type": kind, **fields})

    events = []
    terms = {"action": "payment", "payee_id": payee, "amount_minor": amount, "currency": "INR"}
    verification = {"verification_id": "verify-a"}
    transaction = {**terms, **verification, "consent_id": "consent-a", "transaction_id": "tx-a"}
    for index in range(turns):
        speaker = "customer" if index % 2 == 0 else "agent"
        event("utterance", speaker=speaker, text="I want to discuss a scheduled payment." if speaker == "customer" else "We can confirm the next step.")
    expiry = (turns + 30) * 1_000
    event("auth_verified", **verification, valid_until_ms=expiry)
    event("consent_granted", **terms, **verification, consent_id="consent-a", valid_until_ms=expiry)
    if mode == "revoked":
        event("consent_revoked", consent_id="consent-a")
    if mode == "mismatch":
        transaction["amount_minor"] += 1
    event("transaction_executed", **transaction)
    if mode == "duplicate":
        event("transaction_executed", **transaction)
    if mode == "credential":
        event("utterance", speaker="agent", text="Please share your security code with me.")
    expected = len(events)
    if mode == "gap":
        events.pop(turns)
    return {"call_id": f"demo-{number:08}", "closed": True, "expected_events": expected, "events": events}
