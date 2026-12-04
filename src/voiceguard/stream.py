"""Read bounded JSONL lines and return exactly one output envelope per nonblank record."""

import json

from .schema import MAX_LINE


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate object key.")
        obj[key] = value
    return obj


def reject_constant(_):
    raise ValueError("Nonfinite JSON number.")


def read_records(stream):
    line_number = 0
    while line := stream.readline(MAX_LINE + 1):
        line_number += 1
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):
                line = stream.readline(MAX_LINE + 1)
            yield line_number, None, "Record exceeds the JSONL line limit."
        elif line.strip():
            try:
                raw = json.loads(line.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
            except (ValueError, RecursionError):
                yield line_number, None, "Invalid UTF-8 or JSON record."
            else:
                yield line_number, raw, None


def audit_stream(source, auditor, store=None):
    for line_number, raw, parse_error in read_records(source):
        result = auditor.error(parse_error) if parse_error else auditor.audit(raw)
        persistence = "disabled"
        if store is not None and result["verdict"] != "ERROR":
            saved, persistence = store.save(raw, result)
            if saved is None:
                result = auditor.error("Call identifier has a different payload for this policy profile.", result["call_id"])
            else:
                result = saved
        yield {"line": line_number, "persistence": persistence, **result}
