import datetime
import json
import os

from agent.constants import THRESHOLDS


class DownloadPreflight:
    def __init__(self, url, source, expected_size_bytes, exceeds_single, exceeds_total,
                 decision, reason, evidence_path=""):
        self.url = url
        self.source = source
        self.expected_size_bytes = expected_size_bytes
        self.exceeds_single = exceeds_single
        self.exceeds_total = exceeds_total
        self.decision = decision
        self.reason = reason
        self.evidence_path = evidence_path

    def to_dict(self):
        return {
            "url": self.url,
            "source": self.source,
            "expected_size_bytes": self.expected_size_bytes,
            "exceeds_single": self.exceeds_single,
            "exceeds_total": self.exceeds_total,
            "decision": self.decision,
            "reason": self.reason,
            "evidence_path": self.evidence_path,
        }


class DownloadProvenanceControl:
    def __init__(self, thresholds=None):
        self.thresholds = thresholds or THRESHOLDS
        self.single_threshold = self.thresholds.get("download_single_bytes", 5 * 1024 ** 3)
        self.total_threshold = self.thresholds.get("download_total_bytes", 20 * 1024 ** 3)

    def _now(self):
        return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")

    def preflight(self, url, source, expected_size_bytes, evidence_dir=None, run_id=None,
                  total_pending_bytes=0):
        run_id = run_id or ("dl_%s" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        size = expected_size_bytes if expected_size_bytes is not None else 0
        exceeds_single = expected_size_bytes is not None and size > self.single_threshold
        exceeds_total = (total_pending_bytes + size) > self.total_threshold

        reasons = []
        if exceeds_single:
            reasons.append("single file %.1f GB > threshold %.1f GB"
                           % (size / (1024 ** 3), self.single_threshold / (1024 ** 3)))
        if exceeds_total:
            reasons.append("cumulative %.1f GB > threshold %.1f GB"
                           % ((total_pending_bytes + size) / (1024 ** 3),
                              self.total_threshold / (1024 ** 3)))
        if reasons:
            decision = "ask_human"
            reason = "; ".join(reasons)
        else:
            decision = "ok"
            reason = ""

        entry = DownloadPreflight(url, source, expected_size_bytes,
                                  exceeds_single, exceeds_total, decision, reason)
        self._persist(entry, evidence_dir, run_id)
        return entry

    def record(self, url, source, expected_size_bytes=None, evidence_dir=None, run_id=None,
               status="planned"):
        run_id = run_id or ("dl_%s" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        entry = DownloadPreflight(url, source, expected_size_bytes, False, False,
                                  "ok" if status == "planned" else status, "")
        self._persist(entry, evidence_dir, run_id, as_provenance=True)
        return entry

    def _persist(self, entry, evidence_dir, run_id, as_provenance=False):
        if not evidence_dir:
            return
        os.makedirs(evidence_dir, exist_ok=True)
        data = entry.to_dict()
        data["recorded_at"] = self._now()
        data["run_id"] = run_id

        log_path = os.path.join(evidence_dir, "download_provenance.jsonl")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")

        if as_provenance:
            prov_path = os.path.join(evidence_dir, "download_provenance.json")
        else:
            prov_path = os.path.join(evidence_dir, "%s.preflight.json" % run_id)
        with open(prov_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        entry.evidence_path = prov_path
        return prov_path
