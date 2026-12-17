"""Offline paired audit of fixed visual comparisons. Never queries a provider or changes a verdict."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.visual_rubric import CATEGORY, METHOD, consistent


def _digest(value, size=64):
    return isinstance(value, str) and bool(re.fullmatch(f"[0-9a-f]{{{size}}}", value))


def _eligible(row):
    if not isinstance(row, dict) or not row:
        return "missing"
    if row.get("reused_review") or row.get("unchanged_render"):
        return "reused"
    if row.get("scoring_method") != METHOD or not consistent(row):
        return "unscored"
    call = row.get("visual_call")
    if (not isinstance(call, dict) or call.get("profile_verified") is not True
            or not _digest(call.get("input_sha256")) or not _digest(call.get("invocation"), 32)
            or ("response_id_sha256" in call and not _digest(call["response_id_sha256"]))
            or any(not isinstance(row.get(k), str) or not row[k].strip()
                   for k in ("vision_model", "reasoning_effort"))):
        return "unverified"
    files = row.get("reviewed_files")
    if not isinstance(files, dict) or len(files) < 2 or not all(_digest(v) for v in files.values()):
        return "missing_file_digests"
    return ""


def _identity(row):
    call = row["visual_call"]
    ids = {call["invocation"]}
    if "response_id_sha256" in call:
        ids.add(call["response_id_sha256"])
    return ids


def _compare(first, second, seen):
    for row in (first, second):
        if reason := _eligible(row):
            return {"excluded": reason}
    a, b = first["visual_call"], second["visual_call"]
    if (a["input_sha256"] != b["input_sha256"] or any(first[k] != second[k] for k in (
            "vision_model", "reasoning_effort", "reviewed_files", "scoring_method"))):
        return {"excluded": "different_evidence_or_profile"}
    ids, other = _identity(first), _identity(second)
    if ids & other or seen & (ids | other):
        return {"excluded": "same_call"}
    if a["input_sha256"] in seen:
        return {"excluded": "repeated_pair"}
    seen.update(ids | other | {a["input_sha256"]})
    result = {"verdicts": [first["verdict"], second["verdict"]],
              "response_ids_present": all("response_id_sha256" in x for x in (a, b))}
    for name in ("checks", "effective_checks"):
        left, right = (row["scorecard"][name] for row in (first, second))
        result[name] = {
            "changed": [k for k in CATEGORY if left[k] != right[k]],
            "changed_blockers": [k for k in CATEGORY if (left[k] == "fail") != (right[k] == "fail")],
            "changed_applicability": [k for k in CATEGORY if (left[k] == "na") != (right[k] == "na")],
        }
    return result


def _controls(pairs, rows, expectations):
    """Assess fixed labels independently of agreement. A wrong rejection is not a detection."""
    if not isinstance(expectations, dict) or not expectations:
        raise ValueError("Expected a nonempty object of sample IDs and lists of required failures.")
    totals = dict(planned_pairs=len(expectations), comparable_pairs=0, expected_pass_calls=0,
                  expected_repair_calls=0, false_rejections=0, false_acceptances=0,
                  correct_decisions=0, all_required_defects_found=0, exact_failure_sets=0)
    for name, target in expectations.items():
        if (not isinstance(name, str) or not name.strip() or not isinstance(target, list)
                or any(not isinstance(k, str) or k not in CATEGORY for k in target)
                or len(set(target)) != len(target)):
            raise ValueError("Each sample must map to a list of distinct checklist keys. Use [] for an expected pass.")
        row = rows[name]
        if "excluded" in row:
            continue
        totals["comparable_pairs"] += 1
        row["control"] = []
        for receipt in pairs[name]:
            detected = set(receipt["scorecard"]["failed"])
            missing = sorted(set(target) - detected)
            extra = sorted(detected - set(target))
            passed = receipt["verdict"] == "PASS"
            correct = passed == (not target)
            totals["correct_decisions"] += correct
            totals["exact_failure_sets"] += correct and not missing and not extra
            if target:
                totals["expected_repair_calls"] += 1
                totals["all_required_defects_found"] += not missing
                totals["false_acceptances"] += passed
            else:
                totals["expected_pass_calls"] += 1
                totals["false_rejections"] += not passed
            row["control"].append(dict(correct_decision=correct, missed=missing, additional=extra))
    return totals


def audit(pairs, expectations=None):
    """pairs maps case IDs to the two preregistered receipts, including missing or invalid ones."""
    seen = set()
    rows = {name: _compare(*pair, seen) for name, pair in pairs.items()}
    if isinstance(expectations, dict):
        for name in expectations:
            rows.setdefault(name, {"excluded": "missing"})
    valid = [row for row in rows.values() if "excluded" not in row]
    n = len(valid)
    counts = Counter(tuple(row["verdicts"]) for row in valid)
    accept, revise = "PASS", "NEEDS_REFINEMENT"
    pp, pr, rp, rr = (counts[pair] for pair in ((accept, accept), (accept, revise),
                                               (revise, accept), (revise, revise)))
    expected = (pp + pr) * (pp + rp) + (rr + rp) * (rr + pr)
    # Kappa is undefined for no pairs or two constant, identical classifications.
    kappa = ((n * (pp + rr) - expected) / (n * n - expected)) if n * n != expected else None
    summary = {"method": METHOD, "submitted_pairs": len(rows), "comparable_pairs": n,
               "exclusions": dict(Counter(row["excluded"] for row in rows.values() if "excluded" in row)),
               "pairs_without_two_response_ids": sum(not row["response_ids_present"] for row in valid),
               "verdict_agreement": pp + rr, "verdict_kappa": kappa,
               "both_pass": pp, "pass_then_revise": pr, "revise_then_pass": rp, "both_revise": rr,
               "items_compared": n * len(CATEGORY)}
    for field in ("checks", "effective_checks"):
        summary[field] = {key: sum(len(row[field][key]) for row in valid) for key in (
            "changed", "changed_blockers", "changed_applicability")}
    if expectations is not None:
        summary["controls"] = _controls(pairs, rows, expectations)
    return {"summary": summary, "pairs": rows}


def _read(path):
    try:
        if path.is_file() and path.stat().st_size <= 16 * 1024 * 1024:
            return json.loads(path.read_bytes())
    except (ValueError, OSError, RecursionError):
        pass
    return {}


def read_pairs(root):
    """Use only the first two designated calls. Never select the highest scoring rounds."""
    return {folder.name: [_read(folder / run / "round_1/critique_round_1.json") for run in ("1", "2")]
            for folder in sorted(root.iterdir()) if folder.is_dir() and not folder.is_symlink()}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="Folder containing <sample>/{1,2}/round_1/critique_round_1.json")
    cli.add_argument("--expectations", type=Path, help="Optional JSON mapping sample IDs to known failures or []")
    args = cli.parse_args()
    try:
        result = audit(read_pairs(args.root), _read(args.expectations) if args.expectations else None)
    except (OSError, ValueError) as error:
        cli.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
