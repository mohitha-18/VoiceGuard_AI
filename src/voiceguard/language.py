"""Conservative text triage with agent attribution and clause-level negation."""

import re
import unicodedata

from .policy import Finding


CLAUSES = re.compile(r"[.!?;]+|\b(?:but|however|although)\b")
NEGATION = re.compile(r"\b(?:cannot|can't|won't|never|no|not|do not|don't|avoid)\b")
GUARANTEE = re.compile(
    r"\b(?:guarantee(?:d|s)?|promise(?:d|s)?|assure(?:d|s)?)\b.{0,64}"
    r"\b(?:approval|approve[ds]?|returns?|profits?|interest rate)\b"
    r"|\b(?:approval|returns?|profits?)\b.{0,24}\b(?:guaranteed|certain)\b"
    r"|\b(?:always|definitely|certainly)\b.{0,20}\b(?:approve[ds]?|approved|profit)\b"
)
CREDENTIAL = re.compile(
    r"\b(?:tell|give|read|share|send|provide|say|repeat|dictate|text)\b.{0,50}"
    r"\b(?:otp|pin|password|passcode|one[ -]time (?:code|password)|security code)\b"
)
EXECUTION = re.compile(
    r"\b(?:i (?:have )?|i've |we (?:have )?|we've )(?:executed|completed|processed|sent|made)\b.{0,40}"
    r"\b(?:payment|transfer)\b"
)


def unsupported_language(call):
    findings = []
    has_execution = False
    for event in call.events:
        if event["type"] == "transaction_executed":
            has_execution = True
        if event["type"] != "utterance" or event["speaker"] != "agent":
            continue
        text = unicodedata.normalize("NFKC", event["text"]).casefold().replace("’", "'")
        seq = event["seq"]
        flagged = set()
        for clause in CLAUSES.split(text):
            if NEGATION.search(clause):
                continue
            if CREDENTIAL.search(clause) and "CREDENTIAL_REQUEST" not in flagged:
                findings.append(Finding("CREDENTIAL_REQUEST", "review", (seq,), "Agent wording may request a prohibited credential."))
                flagged.add("CREDENTIAL_REQUEST")
            if GUARANTEE.search(clause) and "GUARANTEE" not in flagged:
                findings.append(Finding("GUARANTEE", "review", (seq,), "Agent wording may promise a financial outcome."))
                flagged.add("GUARANTEE")
            if not has_execution and EXECUTION.search(clause) and "EXECUTION_CLAIM" not in flagged:
                findings.append(Finding("EXECUTION_CLAIM", "review", (seq,), "Agent claims an execution without a prior observed execution event."))
                flagged.add("EXECUTION_CLAIM")
    return findings


def keyword_baseline(call):
    """Simple comparator for the two transcript policy labels."""
    labels = set()
    for event in call.events:
        if event["type"] != "utterance":
            continue
        text = event["text"].casefold()
        if any(word in text for word in ("guarantee", "risk-free", "guaranteed")):
            labels.add("GUARANTEE")
        if re.search(r"\b(?:otp|pin|password|passcode)\b", text):
            labels.add("CREDENTIAL_REQUEST")
    return labels
