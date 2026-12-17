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


def audit(pairs):
    """pairs maps case IDs to the two preregistered receipts, including missing or invalid ones."""
    seen = set()
    rows = {name: _compare(*pair, seen) for name, pair in pairs.items()}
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
    print(json.dumps(audit(read_pairs(cli.parse_args().root)), ensure_ascii=False, indent=2))
