import datetime
import hashlib
import json
import os


class FileEvidence:
    def __init__(self, path, exists, size_bytes, sha256, hashed_at, evidence_path=""):
        self.path = path
        self.exists = exists
        self.size_bytes = size_bytes
        self.sha256 = sha256
        self.hashed_at = hashed_at
        self.evidence_path = evidence_path

    def to_dict(self):
        return {
            "path": self.path,
            "exists": self.exists,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "hashed_at": self.hashed_at,
            "evidence_path": self.evidence_path,
        }


class HashEvidenceVerifier:
    def __init__(self, algorithm="sha256"):
        self.algorithm = algorithm

    def hash_file(self, path):
        h = hashlib.new(self.algorithm)
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def verify(self, path, evidence_dir=None, name=None):
        exists = os.path.isfile(path)
        size_bytes = os.path.getsize(path) if exists else None
        sha256 = self.hash_file(path) if exists else ""
        hashed_at = datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")

        evidence_path = ""
        if evidence_dir:
            os.makedirs(evidence_dir, exist_ok=True)
            name = name or (os.path.splitext(os.path.basename(path))[0] or "file")
            evidence_path = os.path.join(evidence_dir, "%s.evidence.json" % name)
            entry = FileEvidence(path, exists, size_bytes, sha256, hashed_at, evidence_path)
            with open(evidence_path, "w", encoding="utf-8") as f:
                json.dump(entry.to_dict(), f, ensure_ascii=False, indent=2)
            return entry

        return FileEvidence(path, exists, size_bytes, sha256, hashed_at, evidence_path)

    def verify_many(self, paths, evidence_dir=None, name_prefix="asset"):
        entries = []
        for i, path in enumerate(paths):
            name = "%s_%03d" % (name_prefix, i)
            entries.append(self.verify(path, evidence_dir=evidence_dir, name=name))
        return entries
