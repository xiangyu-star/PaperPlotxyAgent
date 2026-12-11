import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path


class JobManager:
    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir).resolve()
        self.jobs_dir = self.base_dir / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def create_job(self, config: dict) -> Path:
        job_id = self._generate_job_id()
        job_dir = self.jobs_dir / job_id
        if job_dir.exists():
            raise FileExistsError(f"Job directory already exists: {job_dir}")
        job_dir.mkdir(parents=True, exist_ok=False)

        subdirs = [
            "input",
            "notes",
            "discovery",
            "source_repo",
            "analysis",
            "reconstruction",
            "validation",
            "final_package",
        ]
        for s in subdirs:
            (job_dir / s).mkdir()

        config_path = job_dir / "input" / "job_config.json"
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)

        self._init_state(job_dir, job_id, config)
        self._copy_input_files(job_dir, config)
        return job_dir

    def load_job(self, job_id: str) -> tuple[Path, dict]:
        job_dir = self.jobs_dir / job_id
        if not job_dir.exists():
            raise FileNotFoundError(f"Job not found: {job_dir}")
        state_path = job_dir / "state.json"
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        return job_dir, state

    def update_state(self, job_dir: Path, updates: dict) -> dict:
        state_path = job_dir / "state.json"
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        state.update(updates)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        return state

    def get_subdir(self, job_dir: Path, name: str) -> Path:
        sub = job_dir / name
        if not sub.exists():
            raise FileNotFoundError(f"Subdirectory not found: {sub}")
        return sub

    def _generate_job_id(self) -> str:
        now = datetime.now()
        ts = now.strftime("%Y%m%d_%H%M%S")
        uid = uuid.uuid4().hex[:8]
        return f"job_{ts}_{uid}"

    def _init_state(self, job_dir: Path, job_id: str, config: dict) -> dict:
        state = {
            "job_id": job_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "config": config,
            "steps": {},
            "status": "created",
        }
        state_path = job_dir / "state.json"
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        return state

    def _copy_input_files(self, job_dir: Path, config: dict) -> None:
        input_dir = job_dir / "input"
        ref_fig = config.get("reference_figure", "")
        if ref_fig and Path(ref_fig).exists():
            dest = input_dir / "figure.png"
            shutil.copy2(ref_fig, dest)

        caption_file = config.get("caption_file", "")
        if caption_file and Path(caption_file).exists():
            shutil.copy2(caption_file, input_dir / "caption.txt")

        methods_file = config.get("methods_file", "")
        if methods_file and Path(methods_file).exists():
            shutil.copy2(methods_file, input_dir / "methods.txt")

        data_path = config.get("data_path", "")
        if data_path and Path(data_path).exists():
            data_dest = input_dir / "data"
            data_dest.mkdir(exist_ok=True)
            if Path(data_path).is_dir():
                for item in Path(data_path).iterdir():
                    if item.is_file():
                        shutil.copy2(item, data_dest / item.name)
            else:
                shutil.copy2(data_path, data_dest / Path(data_path).name)
