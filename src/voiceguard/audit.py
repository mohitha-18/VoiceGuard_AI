"""Run the verifier and emit explanations without persisting raw transcript text."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .language import unsupported_language
from .policy import verify
from .schema import InputError, valid_id, validate_call


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class Auditor:
    def __init__(self, policy_path: Path):
        content = policy_path.read_bytes()
        policy = json.loads(content)
        self.version = policy["version"]
        self.severities = policy["severities"]
        self.profile = hashlib.sha256(__version__.encode() + b"\0" + content).hexdigest()

    def audit(self, raw):
        call_id = raw.get("call_id") if isinstance(raw, dict) else None
        if not valid_id(call_id):
            call_id = None
        try:
            call = validate_call(raw)
        except InputError as error:
            return self.error(str(error), call_id)

        findings = verify(call) + unsupported_language(call)
        levels = {finding.level for finding in findings}
        if "fail" in levels:
            verdict = "FAIL"
        elif "review" in levels:
            verdict = "REVIEW"
        else:
            verdict = "PASS"
        return {
            "call_id": call.call_id,
            "verdict": verdict,
            "policy_version": self.version,
            "engine_version": __version__,
            "profile": self.profile,
            "event_count": len(call.events),
            "findings": [
                {**asdict(finding), "evidence": list(finding.evidence), "severity": self.severities[finding.policy_id]}
                for finding in findings
            ],
        }

    def error(self, reason, call_id=None):
        return {
            "call_id": call_id,
            "verdict": "ERROR",
            "policy_version": self.version,
            "engine_version": __version__,
            "profile": self.profile,
            "findings": [],
            "error": reason,
        }
