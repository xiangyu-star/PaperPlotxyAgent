import datetime
import json
import os
import platform
import subprocess
import sys


class PythonEnvironment:
    def snapshot(self, evidence_dir=None, name="python_environment"):
        packages = self._packages()
        snapshot = {
            "name": name,
            "python_version": platform.python_version(),
            "executable": sys.executable,
            "platform": sys.platform,
            "machine": platform.machine(),
            "packages": packages,
        }
        return self._persist(snapshot, evidence_dir, "%s.json" % name)

    def _packages(self):
        try:
            from importlib import metadata
            dists = {}
            for dist in metadata.distributions():
                pkg_name = (dist.metadata.get("Name") or "").strip()
                if pkg_name:
                    dists[pkg_name] = dist.version or ""
            return dists
        except Exception:
            return {}

    def _persist(self, snapshot, evidence_dir, filename):
        snapshot["recorded_at"] = datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
        if evidence_dir:
            os.makedirs(evidence_dir, exist_ok=True)
            path = os.path.join(evidence_dir, filename)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=2)
            snapshot["evidence_path"] = path
        return snapshot


class REnvironment:
    def detect(self, rscript="Rscript", timeout_seconds=15):
        try:
            proc = subprocess.run([rscript, "--version"], capture_output=True, text=True,
                                  timeout=timeout_seconds)
            out = (proc.stdout or "") + (proc.stderr or "")
            return {"available": proc.returncode == 0, "raw": out.strip()}
        except Exception:
            return {"available": False, "raw": ""}

    def snapshot(self, evidence_dir=None, name="r_environment", rscript=None, data=None):
        detected = {}
        if data is not None:
            detected = dict(data)
        elif rscript:
            detected = self.detect(rscript=rscript)
        else:
            detected = {"available": False, "detection": "rscript not probed"}

        snapshot = {
            "name": name,
            "interface": "REnvironment.snapshot(data=...) or rscript probe",
            "r": detected,
        }
        if evidence_dir:
            os.makedirs(evidence_dir, exist_ok=True)
            path = os.path.join(evidence_dir, "%s.json" % name)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=2)
            snapshot["evidence_path"] = path
        return snapshot
