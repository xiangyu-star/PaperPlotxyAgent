"""Targeted snapshot: native capability for scoped file snapshots.

Allows a snapshot_targets_manifest to specify:
- explicit key files (full hash)
- small files (full hash)
- large files (reuse existing provenance hash)
- directory file-list summaries (size/mtime)
- exclusions (cache/env/large unrelated dirs)

Never full-scans large job trees by default (avoids timeouts). Outputs a unified
snapshot schema.
"""

import hashlib
import json
import os


class SnapshotError(Exception):
    pass


SMALL_FILE_MAX = 5 * 1024 * 1024


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(case_dir, path):
    return os.path.relpath(path, case_dir) if os.path.isfile(path) else path


class TargetedSnapshot:
    def __init__(self, case_dir, manifest=None):
        self.case_dir = case_dir
        self.manifest = manifest or {}
        self.entries = {}
        self.exclusions = set(self.manifest.get("exclusions") or [])
        self.provenance_hashes = {}

    def _excluded(self, rel):
        parts = rel.replace("\\", "/").split("/")
        for ex in self.exclusions:
            if ex in parts:
                return True
        return False

    def _entry(self, full, mode="full_hash"):
        st = os.stat(full)
        rel = _rel(self.case_dir, full)
        base = {
            "path": rel,
            "size_bytes": st.st_size,
            "mtime_ns": st.st_mtime_ns,
        }
        if mode == "full_hash" or (mode == "auto" and st.st_size <= SMALL_FILE_MAX):
            base["sha256"] = _sha256(full)
            base["hash_mode"] = "full_sha256"
        elif mode == "reuse_provenance":
            base["sha256"] = self.provenance_hashes.get(rel, "")
            base["hash_mode"] = "reuse_provenance"
        else:
            base["hash_mode"] = "none"
        return base

    def _directory_summary(self, full_dir):
        files = []
        total = 0
        for root, _, fs in os.walk(full_dir):
            for fn in fs:
                rel = os.path.relpath(os.path.join(root, fn), self.case_dir)
                if self._excluded(rel):
                    continue
                p = os.path.join(root, fn)
                st = os.stat(p)
                files.append({"path": rel, "size_bytes": st.st_size,
                              "mtime_ns": st.st_mtime_ns})
                total += st.st_size
        return {"path": os.path.relpath(full_dir, self.case_dir),
                "file_count": len(files),
                "total_size_bytes": total,
                "files": sorted(files, key=lambda x: x["path"])}

    def set_provenance(self, provenance_hashes):
        self.provenance_hashes = provenance_hashes or {}
        return self

    def snapshot(self):
        """Build the unified snapshot from the manifest."""
        targets = self.manifest.get("targets") or {}
        self.entries = {}

        # explicit key files -> full hash
        for rel in targets.get("key_files") or []:
            full = os.path.join(self.case_dir, rel) if not os.path.isabs(rel) else rel
            if os.path.isfile(full):
                self.entries[rel] = self._entry(full, mode="full_hash")
            else:
                self.entries[rel] = {"path": rel, "exists": False}

        # small files -> full hash
        for rel in targets.get("small_files") or []:
            full = os.path.join(self.case_dir, rel) if not os.path.isabs(rel) else rel
            if os.path.isfile(full):
                self.entries[rel] = self._entry(full, mode="auto")
            else:
                self.entries[rel] = {"path": rel, "exists": False}

        # large files -> reuse provenance hash (no re-hash of huge file)
        for rel in targets.get("large_files") or []:
            full = os.path.join(self.case_dir, rel) if not os.path.isabs(rel) else rel
            if os.path.isfile(full):
                self.entries[rel] = self._entry(full, mode="reuse_provenance")
            else:
                self.entries[rel] = {"path": rel, "exists": False}

        # directory summaries
        dir_summaries = []
        for rel in targets.get("directory_summaries") or []:
            full = os.path.join(self.case_dir, rel) if not os.path.isabs(rel) else rel
            if os.path.isdir(full):
                dir_summaries.append(self._directory_summary(full))
            else:
                dir_summaries.append({"path": rel, "exists": False})

        return {
            "schema_version": "1.0",
            "case_dir": self.case_dir,
            "snapshot_targets_manifest": self.manifest,
            "snapshot_time": _now(),
            "entries": self.entries,
            "directory_summaries": dir_summaries,
            "exclusions_applied": sorted(self.exclusions),
            "default_scan_mode": self.manifest.get("default_scan_mode", "targeted"),
        }

    def write_report(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        report = self.snapshot()
        path = os.path.join(out_dir, "targeted_snapshot.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        return path


def _now():
    import datetime
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
