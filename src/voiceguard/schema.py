"""Validate the telemetry boundary before policy evaluation."""

import re
from dataclasses import dataclass


MAX_LINE = 1_048_576
MAX_EVENTS = 8_000
MAX_UTTERANCE = 4_000
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
CURRENCY = re.compile(r"[A-Z]{3}\Z")
DETAILS = {"action", "payee_id", "currency", "amount_minor"}
EVENT_FIELDS = {
    "auth_verified": {"verification_id", "valid_until_ms"},
    "auth_ended": set(),
    "consent_granted": {"consent_id", "verification_id", "valid_until_ms"} | DETAILS,
    "consent_revoked": {"consent_id"},
    "transaction_executed": {"transaction_id", "consent_id", "verification_id"} | DETAILS,
    "private_data_disclosed": {"verification_id"},
    "customer_opted_out": set(),
    "collection_pitch": set(),
    "escalation_required": {"case_id"},
    "escalation_completed": {"case_id"},
    "utterance": {"speaker", "text"},
}


class InputError(ValueError):
    """A record cannot be interpreted safely."""


@dataclass(frozen=True)
class Call:
    call_id: str
    events: list
    gaps: tuple[str, ...]


def valid_id(value):
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def bounded_int(value, minimum=0, maximum=2**53 - 1):
    return type(value) is int and minimum <= value <= maximum


def validate_event(event):
    if not isinstance(event, dict) or not bounded_int(event.get("seq"), 1, MAX_EVENTS):
        raise InputError("Event requires an integer sequence within the supported range.")
    seq = event["seq"]
    kind = event.get("type")
    if not isinstance(kind, str) or kind not in EVENT_FIELDS:
        raise InputError(f"Event {seq} has an unsupported type.")
    fields = EVENT_FIELDS[kind]
    if set(event) != fields | {"seq", "ts_ms", "type"}:
        raise InputError(f"Event {seq} has missing or unexpected fields.")
    if not bounded_int(event["ts_ms"]):
        raise InputError(f"Event {seq} has an invalid timestamp.")
    for key in fields:
        value = event[key]
        if key.endswith("_id") and not valid_id(value):
            raise InputError(f"Event {seq} has an invalid {key}.")
    if "valid_until_ms" in fields and not bounded_int(event["valid_until_ms"], event["ts_ms"] + 1):
        raise InputError(f"Event {seq} requires an expiry after its timestamp.")
    if "amount_minor" in fields:
        if not bounded_int(event["amount_minor"], 1):
            raise InputError(f"Event {seq} requires positive integer minor units.")
        if not isinstance(event["currency"], str) or not CURRENCY.fullmatch(event["currency"]):
            raise InputError(f"Event {seq} requires a three-letter currency code.")
        if event["action"] not in ("payment", "transfer"):
            raise InputError(f"Event {seq} has an unsupported transaction action.")
    if kind == "utterance":
        if event["speaker"] not in ("agent", "customer"):
            raise InputError(f"Event {seq} has an invalid speaker.")
        if not isinstance(event["text"], str) or not 0 < len(event["text"]) <= MAX_UTTERANCE:
            raise InputError(f"Event {seq} has an invalid utterance length.")


def validate_call(raw):
    if not isinstance(raw, dict):
        raise InputError("A call must be a JSON object.")
    if set(raw) != {"call_id", "closed", "expected_events", "events"}:
        raise InputError("A call requires call_id, closed, expected_events and events.")
    if not valid_id(raw["call_id"]):
        raise InputError("A call requires a valid opaque call_id.")
    if type(raw["closed"]) is not bool:
        raise InputError("closed must be a JSON boolean.")
    expected = raw["expected_events"]
    if expected is not None and not bounded_int(expected, 1, MAX_EVENTS):
        raise InputError("expected_events must be null or a positive integer within the event limit.")
    events = raw["events"]
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise InputError("events must be an array within the event limit.")

    gaps = []
    if not raw["closed"]:
        gaps.append("Call lacks a trusted closure.")
    if expected is None or len(events) != expected:
        gaps.append("Event count does not match a trusted completion count.")
    previous_seq = 0
    previous_time = 0
    for event in events:
        validate_event(event)
        seq, timestamp = event["seq"], event["ts_ms"]
        if seq <= previous_seq or timestamp < previous_time:
            raise InputError(f"Event {seq} is duplicated or out of order.")
        if seq != previous_seq + 1 and "Event sequence has gaps." not in gaps:
            gaps.append("Event sequence has gaps.")
        previous_seq, previous_time = seq, timestamp
    if expected is not None and previous_seq > expected:
        raise InputError("Event sequence exceeds the trusted completion count.")
    return Call(raw["call_id"], events, tuple(gaps))
