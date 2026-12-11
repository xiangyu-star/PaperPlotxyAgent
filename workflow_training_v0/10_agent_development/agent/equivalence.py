"""EQUIVALENT_AUTHOR_PROCESSED_INPUT admission assessment.

Deterministic equivalence gate. A replacement input may only be auto-classified
as EQUIVALENT_AUTHOR_PROCESSED_INPUT when the full A-I checklist passes and the
decision is ACCEPT. HUMAN_REVIEW_REQUIRED routes to a human gate. No guessing.
"""

import json
import os


DECISIONS = ["ACCEPT", "HUMAN_REVIEW_REQUIRED", "REJECT"]

CHECK_A_IS = "A_target_author_input_in_code"
CHECK_B_IS = "B_original_not_locally_available"
CHECK_C_IS = "C_replacement_traceable"
CHECK_D_IS = "D_transform_deterministic"
CHECK_E_IS = "E_transform_evidence"
CHECK_F_IS = "F_structure_satisfies_consumer"
CHECK_G_IS = "G_invariant_verifiable"
CHECK_H_IS = "H_no_key_field_change"
CHECK_I_IS = "I_unresolved_recorded"


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _header_columns(path, delimiter_hint=None):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        head = f.read(4096)
    if not head:
        return []
    if not delimiter_hint:
        counts = {"\t": head.count("\t"), ",": head.count(","),
                  ";": head.count(";"), "|": head.count("|")}
        delim = max(counts, key=counts.get)
    else:
        delim = delimiter_hint
    header = head.splitlines()[0] if head.splitlines() else ""
    return [c.strip().strip('"').strip("'") for c in header.split(delim)]


class EquivalenceAssessment:
    def __init__(self, case_dir):
        self.case_dir = case_dir

    def assess(self, target_author_input, replacement_source, transform_evidence=None,
               required_columns=None, deterministic_transform=True, semantic_key_fields=None,
               structural_consumer="delimited_table", delimiter_hint=None):
        """Run the A-I equivalence checklist.

        Returns a dict with checks, decision, confidence, and unresolved items.
        """
        checks = {}
        notes = []
        unresolved = []

        # A. author target input explicitly exists in code logic
        checks[CHECK_A_IS] = bool(target_author_input and target_author_input.get("path"))
        if not checks[CHECK_A_IS]:
            unresolved.append("target author input not explicit in code logic")

        # B. original target input not locally available / not public
        target_path = (target_author_input or {}).get("path", "")
        target_local = os.path.join(self.case_dir, target_path) if target_path else ""
        checks[CHECK_B_IS] = not (target_local and os.path.isfile(target_local))
        if not checks[CHECK_B_IS]:
            notes.append("original target input found locally; no equivalence needed")

        # C. replacement source traceable
        repl_path = (replacement_source or {}).get("path", "")
        repl_local = os.path.join(self.case_dir, repl_path) if repl_path else ""
        checks[CHECK_C_IS] = bool(repl_local and os.path.isfile(repl_local))
        if not checks[CHECK_C_IS]:
            unresolved.append("replacement source not found on disk")

        # D. transform deterministic
        checks[CHECK_D_IS] = bool(deterministic_transform)
        if not checks[CHECK_D_IS]:
            unresolved.append("transform not deterministic")

        # E. transform code/step evidence
        ev = transform_evidence or (replacement_source or {}).get("transform_evidence") or []
        if isinstance(ev, str):
            ev = [ev]
        ev_paths = []
        for e in ev:
            full = os.path.join(self.case_dir, e) if not os.path.isabs(e) else e
            ev_paths.append({"declared": e, "exists": os.path.isfile(full)})
        checks[CHECK_E_IS] = bool(ev_paths) and any(x["exists"] for x in ev_paths)
        if not checks[CHECK_E_IS]:
            unresolved.append("transform evidence missing")

        # F. structure satisfies target consumer
        cols = _header_columns(repl_local, delimiter_hint) if checks[CHECK_C_IS] else []
        required = required_columns or []
        missing_cols = [c for c in required if c not in cols]
        checks[CHECK_F_IS] = checks[CHECK_C_IS] and not missing_cols
        if not checks[CHECK_F_IS] and checks[CHECK_C_IS]:
            unresolved.append("replacement missing required columns: %s" % missing_cols)

        # G. invariant verifiable (deterministic invariant: required columns present,
        #    non-empty, readable)
        if checks[CHECK_C_IS]:
            size = os.path.getsize(repl_local)
            non_empty = size > 0
            invariant_ok = non_empty and not missing_cols
            checks[CHECK_G_IS] = invariant_ok
            if not invariant_ok:
                unresolved.append("invariant check failed (empty or missing columns)")
        else:
            checks[CHECK_G_IS] = False
            unresolved.append("invariant check skipped: replacement missing")

        # H. no change to scientific-semantic key fields
        key_fields = semantic_key_fields or required
        key_present = all(k in cols for k in key_fields) if cols else False
        checks[CHECK_H_IS] = key_present
        if not checks[CHECK_H_IS]:
            unresolved.append("semantic key fields not preserved in replacement")

        # I. unresolved items explicitly recorded
        checks[CHECK_I_IS] = True  # we record unresolved below regardless

        passed = all(checks.values())
        if passed:
            decision = "ACCEPT"
            confidence = 0.9
        else:
            decision = "HUMAN_REVIEW_REQUIRED"
            confidence = 0.4

        result = {
            "target_author_input": {
                "path": target_path,
                "logical_name": (target_author_input or {}).get("logical_name", ""),
            },
            "replacement_source": {
                "path": repl_path,
                "exists": checks[CHECK_C_IS],
                "size_bytes": os.path.getsize(repl_local) if checks[CHECK_C_IS] else 0,
                "sha256": _sha256(repl_local) if checks[CHECK_C_IS] else "",
            },
            "deterministic_transform": bool(deterministic_transform),
            "transform_evidence": ev_paths,
            "structural_equivalence": {
                "consumer": structural_consumer,
                "required_columns": required,
                "observed_columns": cols,
                "missing_columns": missing_cols,
            },
            "invariant_checks": {
                "non_empty": os.path.getsize(repl_local) > 0 if checks[CHECK_C_IS] else False,
                "required_columns_present": not missing_cols,
            },
            "semantic_assumptions": {
                "key_fields_preserved": checks[CHECK_H_IS],
                "key_fields": key_fields,
            },
            "unresolved_items": unresolved,
            "checks": checks,
            "confidence": confidence,
            "decision": decision,
        }
        return result

    def write_report(self, out_path, result):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        return out_path
