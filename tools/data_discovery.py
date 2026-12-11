import json
import re
from pathlib import Path


class DataDiscovery:
    def discover(self, paper_record: dict, code_sources: dict, job_dir: Path) -> dict:
        discovery_dir = job_dir / "discovery"
        discovery_dir.mkdir(parents=True, exist_ok=True)

        data_avail = paper_record.get("data_availability", "")
        code_avail = paper_record.get("code_availability", "")

        sources = []

        # Parse data availability
        sources.extend(self._parse_data_availability(data_avail))

        # Check for repository-bundled data
        repo_url = code_sources.get("selected_repository", "")
        if repo_url:
            sources.append({
                "url": f"{repo_url}/tree/main",
                "type": "repository_bundled",
                "description": "Repository may contain example/required data files",
                "priority": 1,
                "status": "to_check",
            })

        # Check Single Cell Portal references
        scp_match = re.search(r"(SCP\d+)", data_avail + code_avail, re.I)
        if scp_match:
            sources.append({
                "url": f"https://singlecell.broadinstitute.org/single_cell/study/{scp_match.group(1)}",
                "type": "public_direct_download",
                "description": f"Single Cell Portal study {scp_match.group(1)}",
                "priority": 2,
                "status": "identified",
            })

        # GEO
        geo_match = re.search(r"(GSE\d+)", data_avail, re.I)
        if geo_match:
            sources.append({
                "url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={geo_match.group(1)}",
                "type": "public_registration_required",
                "description": f"GEO dataset {geo_match.group(1)}",
                "priority": 3,
                "status": "identified",
            })

        # dbGaP
        dbgap_match = re.search(r"(phs\d+)", data_avail, re.I)
        if dbgap_match:
            sources.append({
                "url": f"https://www.ncbi.nlm.nih.gov/projects/gap/cgi-bin/study.cgi?study_id={dbgap_match.group(1)}",
                "type": "controlled_access",
                "description": f"dbGaP study {dbgap_match.group(1)}",
                "priority": 5,
                "status": "identified",
            })

        # Zenodo
        zenodo_match = re.search(r"(zenodo\.org/[^\s\)]+)", data_avail, re.I)
        if zenodo_match:
            sources.append({
                "url": f"https://{zenodo_match.group(1)}",
                "type": "public_direct_download",
                "description": "Zenodo dataset",
                "priority": 2,
                "status": "identified",
            })

        result = {
            "data_sources": sources,
            "recommended_order": sorted(sources, key=lambda x: x.get("priority", 99)),
        }

        with open(discovery_dir / "data_sources.json", "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        return result

    def _parse_data_availability(self, text: str) -> list[dict]:
        sources = []
        if not text:
            return sources

        url_patterns = [
            (r"(https?://[^\s\)]+)", "public_direct_download"),
        ]

        for pattern, dtype in url_patterns:
            for m in re.finditer(pattern, text):
                url = m.group(1).rstrip(".,)")
                sources.append({
                    "url": url,
                    "type": dtype,
                    "description": f"Found in Data Availability: {url[:100]}",
                    "priority": 2,
                    "status": "identified",
                })

        return sources
