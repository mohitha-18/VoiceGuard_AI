"""Score policy behavior on labeled calls with labels supplied out of band."""

import json
from collections import Counter

from voiceguard.language import keyword_baseline
from voiceguard.schema import validate_call
from voiceguard.stream import read_records


LANGUAGE_LABELS = {"GUARANTEE", "CREDENTIAL_REQUEST"}


def scores(expected, predicted):
    tp, fp, fn, tn = 0, 0, 0, 0
    for truth, guess in zip(expected, predicted, strict=True):
        tp += truth and guess
        fp += not truth and guess
        fn += truth and not guess
        tn += not truth and not guess
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / (tp + fn), 4) if tp + fn else None,
        "f1": round(2 * tp / (2 * tp + fp + fn), 4) if 2 * tp + fp + fn else None,
    }


def label_metrics(expected, predicted):
    labels = sorted(set().union(*expected, *predicted))
    per_policy = {
        label: scores([label in truth for truth in expected], [label in guess for guess in predicted])
        for label in labels
    }
    return {
        "micro": scores(
            [label in truth for truth in expected for label in labels],
            [label in guess for guess in predicted for label in labels],
        ),
        "per_policy": per_policy,
    }


def evaluate_corpus(input_path, labels_path, auditor):
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    truth, prediction, baseline = [], [], []
    verdicts, errors = Counter(), []
    seen, matched, adversarial_total, adversarial_matched = set(), 0, 0, 0
    with input_path.open("rb") as source:
        for line, raw, problem in read_records(source):
            if problem:
                raise ValueError(f"Challenge data contains invalid JSON at line {line}.")
            key = raw["call_id"]
            if key in seen or key not in labels:
                raise ValueError(f"Duplicate or unlabeled challenge call {key}.")
            seen.add(key)
            expected = labels[key]
            result = auditor.audit(raw)
            verdicts[result["verdict"]] += 1
            wanted = set(expected["labels"])
            if unknown := wanted - auditor.severities.keys():
                raise ValueError(f"Challenge call {key} has unknown policy labels: {', '.join(sorted(unknown))}.")
            found = {item["policy_id"] for item in result["findings"]}
            truth.append(wanted)
            prediction.append(found)
            baseline.append(keyword_baseline(validate_call(raw)) if result["verdict"] != "ERROR" else set())
            match = wanted == found and expected["verdict"] == result["verdict"]
            matched += match
            if expected["adversarial"]:
                adversarial_total += 1
                adversarial_matched += match
            if not match:
                errors.append({"call_id": key, "expected_verdict": expected["verdict"], "actual_verdict": result["verdict"],
                               "missing_labels": sorted(wanted - found), "extra_labels": sorted(found - wanted)})
    if seen != labels.keys() or not seen:
        raise ValueError("Challenge inputs and labels must cover the same nonempty ID set.")
    language_truth = [items & LANGUAGE_LABELS for items in truth]
    critical = {label for label, severity in auditor.severities.items() if severity == "critical"}
    critical_metrics = label_metrics([items & critical for items in truth], [items & critical for items in prediction])
    return {
        "calls": len(seen), "policy_profile": auditor.profile,
        "exact_call_matches": matched, "verdict_counts": dict(verdicts),
        "review_rate": round(verdicts["REVIEW"] / len(seen), 4),
        "adversarial_exact_matches": adversarial_matched, "adversarial_cases": adversarial_total,
        "critical_label_recall": critical_metrics["micro"]["recall"],
        "critical_policy_labels": critical_metrics,
        "all_policy_labels": label_metrics(truth, prediction),
        "language_policy_labels": {
            "keyword_baseline": label_metrics(language_truth, baseline),
            "context_rules": label_metrics(language_truth, [items & LANGUAGE_LABELS for items in prediction]),
        },
        "mismatches": errors,
    }
