import csv
from contextlib import nullcontext
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import pymupdf

from agent.react_tool_agent import ReActToolAgent, build_default_registry, stage_issue
from agent.source_recovery import SourceRecovery
from tools.literature_resolver import _parse_epmc_xml, _repository_files
from tools.published_panel import measure_panel


class SourceRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.work = self.root / "jobs/demo/_work"
        self.work.mkdir(parents=True)

    def test_separate_raster_bands_use_absolute_pixel_edges(self):
        source = self.work / "panel.png"
        image = Image.new("RGB", (12, 9), "white")
        for y in (1, 2, 6, 7):
            image.putpixel((4, y), (4, 131, 193))
        image.save(source)
        info, preview = measure_panel(self.work, source, clip=[2, 1, 11, 8], colour="#0080C0", tolerance=4)
        with Image.open(BytesIO(preview.getvalue())) as view:
            self.assertEqual(view.size, (9, 7))
        with (self.work / info["colour_runs"]["path"]).open() as stream:
            rows = list(csv.reader(stream, delimiter="\t"))
        self.assertEqual([list(map(float, row)) for row in rows[1:]], [[4.5, 1, 3], [4.5, 6, 8]])
        self.assertEqual(info["unit"], "px")
        with self.assertRaises(ValueError):
            measure_panel(self.work, source, clip=[0, 0, 13, 8])

    def test_pdf_coordinates_and_measurements_are_local_and_opt_in(self):
        pdf = self.work / "paper.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=240, height=160)
            page.draw_line((16, 22), (130, 22), width=0.5, color=(1, 0, 0))
            page.draw_circle((180, 120), 4)
            page.set_rotation(90)
            doc.save(pdf)
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        args = {"file_path": str(pdf), "clip": [10, 10, 140, 80]}
        run = lambda: json.loads(registry.execute("measure_published_panel", args))
        self.assertFalse(run()["ok"])
        registry.allow_published_geometry = True
        info = run()
        self.assertEqual(info["vector_marks"]["rows"], 1)
        self.assertIn("16.0\t22.0\t130.0\t22.0\t#FF0000", (self.work / info["vector_marks"]["path"]).read_text())
        self.assertEqual(info["unit"], "pt")
        self.assertNotIn("base64", str(info))
        self.assertTrue(registry.measurement_preview)
        args["file_path"] = str(self.root / "other.pdf")
        self.assertIn("error", run())

    def test_only_untried_discovered_urls_survive_and_mismatch_exits(self):
        state = SourceRecovery()
        result = {"article_pdf_links": [{"url": "https://test.org/a.pdf"}],
                  "supplementary_indexes": [{"url": "https://test.org/si"}],
                  "supplementary_index_checks": [{"url": "https://test.org/si"}],
                  "supplementary_candidates": [{"href": "local.pdf"}, {"href": "javascript:bad"}]}
        state.observe("extract_paper_sources", {}, json.dumps(result))
        self.assertEqual([r["url"] for r in state.remaining(self.work, False)["untried_links"]],
                         ["https://test.org/a.pdf"])
        self.assertFalse(state.hint(self.work, True, "STATUS: BLOCKED\nBLOCKER: PANEL_MISMATCH"))
        state.observe("download_to_job", {"url": "https://test.org/a.pdf#page=2"}, '{"ok":false}')
        self.assertFalse(state.hint(self.work, False))

    def test_binary_probe_still_needs_one_download_with_redirect_deduplication(self):
        state = SourceRecovery()
        original = "https://test.org/supplement"
        actual = "https://files.test.org/table.xlsx"
        state.observe("extract_paper_sources", {}, json.dumps({
            "supplementary_candidates": [{"url": original, "matches_figure": True}]}))
        probe = {"ok": False, "access_status": "binary_file", "source_url": actual, "content_length": 982}
        state.observe("fetch_url", {"url": original}, json.dumps(probe))
        route, = state.remaining(self.work, False)["untried_links"]
        self.assertEqual((route["action"], route["url"], route["size_bytes"]), ("download_to_job", actual, 982))
        state.observe("download_to_job", {"url": actual}, json.dumps({"ok": True, "url": actual}))
        state.observe("fetch_url", {"url": original}, json.dumps(probe))
        self.assertFalse(state.hint(self.work, False))

    def test_checked_binary_index_is_downloadable_but_denied_index_is_not_repeated(self):
        state = SourceRecovery()
        state.observe("extract_paper_sources", {}, json.dumps({
            "supplementary_index_checks": [
                {"url": "https://test.org/files", "access_status": "binary_file"},
                {"url": "https://test.org/denied", "access_status": "access_denied"}],
            "supplementary_indexes": [{"url": "https://test.org/denied"}]}))
        route, = state.remaining(self.work, False)["untried_links"]
        self.assertEqual(route["url"], "https://test.org/files")
        self.assertEqual(route["action"], "download_to_job")

    def test_article_repository_links_and_identifiers_recover_same_record_once(self):
        state = SourceRecovery()
        article = _parse_epmc_xml("""<article><body><sec><title>Data availability</title>
            <p>Files at https://zenodo.org/records/12345 and 10.5281/zenodo.12345.
            Code at https://github.com/example/analysis. Project PRJNA12345, study GSE4321.</p>
            </sec></body></article>""")
        # PMC's public archive can return media and the JATS data links together.
        article.update(source_url="https://archive.test/article.xml", repository_files=[])
        state.observe("extract_paper_sources", {}, json.dumps(article))
        index = "https://zenodo.org/api/records/12345"
        state.observe("search_preprint_and_oa", {}, json.dumps({
            "zenodo_records": [{"html_url": "https://zenodo.org/records/12345"}]}))
        entries = state.remaining(self.work, False)["untried_links"]
        self.assertEqual(entries[0], {"kind": "repository_index", "url": index})
        self.assertEqual([r["url"] for r in entries].count(index), 1)
        self.assertIn("https://github.com/example/analysis", [r["url"] for r in entries])
        self.assertEqual(sum(r["kind"] == "accession" for r in entries), 2)
        state.observe("fetch_url", {"url": index}, '{"ok":false,"access_status":"access_denied"}')
        state.observe("extract_paper_sources", {}, json.dumps(article))
        self.assertNotIn(index, [r["url"] for r in state.remaining(self.work, False)["untried_links"]])

    def test_ranked_file_hints_preserve_specific_figure_family_and_ignore_api_chatter(self):
        index = "https://zenodo.org/api/records/12345"
        files = [(f"large_{n}.rds", 1_000_000_000) for n in range(20)]
        files.extend([("Figure_2E.csv", 200), ("scripts.zip", 600), ("README.xlsx", 400),
                      ("Supplementary_Figure_2E.csv", 800), ("extra.csv", 550)])
        payload = {"files": [{"key": name, "size": size, "links": {"content": f"{index}/files/{name}/content"}}
                             for name, size in files]}
        result = _repository_files(payload, index)
        result.update(source_url=index, code_and_data_urls=["https://zenodo.org/api/records/99999"])
        state = SourceRecovery()
        for _ in range(2):
            state.observe("fetch_url", {"url": index, "figure_id": "Figure S2E"}, json.dumps(result))
        entries = state.remaining(self.work, False)["untried_links"]
        self.assertEqual(len(entries), 6)
        self.assertEqual([r["name"] for r in entries[:3]], ["Supplementary_Figure_2E.csv", "README.xlsx", "scripts.zip"])
        self.assertEqual(len({r["url"] for r in entries}), 6)
        self.assertTrue(all(r["action"] == "download_to_job" for r in entries))
        self.assertNotIn("99999", state.hint(self.work, False))

    def test_malformed_or_large_indexes_do_not_displace_new_target_evidence(self):
        state = SourceRecovery()
        state.observe("fetch_url", {}, json.dumps({"repository_files": [None, {}, {"name": ["bad"]},
            {"name": "bad", "url": "javascript:bad"}, {"name": "bad", "url": "https://user@test.org/"}]}))
        self.assertFalse(state.hint(self.work, False))
        for i in range(4):
            state.observe("fetch_url", {}, json.dumps({"repository_files": [
                {"name": "large.zip", "url": f"https://test.org/{i}/{j}", "size_bytes": 2**30} for j in range(40)]}))
        state.observe("fetch_url", {}, json.dumps({"repository_files": [
            {"name": "readme.txt", "url": "https://test.org/guide", "size_bytes": 100}]}))
        self.assertLessEqual(len(state.leads), 96)
        self.assertEqual(state.remaining(self.work, False)["untried_links"][0]["url"], "https://test.org/guide")

    def test_one_targeted_recovery_does_not_override_a_second_block(self):
        panel = self.work / "target.jpg"
        Image.new("RGB", (40, 30), "white").save(panel)
        for allowed, calls in [(False, 1), (True, 2)]:
            agent = ReActToolAgent(project_root=self.root, provider=Mock())
            agent.chat_turn = Mock(return_value={"status": "completed", "steps_used": 1,
                                                "final_answer": "STATUS: BLOCKED\nBLOCKER: ACCESS"})
            report = agent.run_staged_reproduction("paper", "Fig. 2f", "demo", verbose=False,
                                                   allow_published_geometry=allowed)
            self.assertEqual(agent.chat_turn.call_count, calls)
            self.assertEqual(report["overall_status"], "BLOCKED")
            self.assertEqual(report["allow_published_geometry"], allowed)
            if allowed:
                self.assertIn("target.jpg", agent.chat_turn.call_args.args[0])
                self.assertEqual(report["budget"]["events"][-1]["event"], "source_recovery")
                with self.assertRaisesRegex(ValueError, "geometry setting"):
                    agent.run_staged_reproduction("paper", "Fig. 2f", "demo", verbose=False, resume=True)

    def test_archive_records_keep_only_unchecked_matching_versions(self):
        state = SourceRecovery()
        evidence = {"article_archive_indexes": [{"url": "https://test.org/index"}],
                    "article_archive_checks": [{"url": "https://test.org/index"}],
                    "source_article_version": "2",
                    "article_archive_records": [None, {"version": "1", "url": "https://test.org/old"},
                                                {"version": "2", "url": "https://test.org/v2"}]}
        state.observe("extract_paper_sources", {}, json.dumps(evidence))
        state.observe("search_preprint_and_oa", {}, json.dumps({
            "openalex": {"locations": [None, "bad location"]},
            "preprints": [{"jats_xml_url": "https://test.org/paper.xml"}],
        }))
        self.assertEqual([r["url"] for r in state.remaining(self.work, False)["untried_links"]],
                         ["https://test.org/v2", "https://test.org/paper.xml"])

    def test_unverified_pdf_never_replaces_a_complete_download(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        destination = self.work / "paper.pdf"
        good = b"%PDF-1.7\nvalid header"
        expected = hashlib.md5(good, usedforsecurity=False).hexdigest()
        args = {"url": "https://test.org/paper.pdf?md5=" + expected, "rel_path": "demo/_work/paper.pdf"}
        for payload in (good, b"invalid", good + b"changed"):
            response = Mock(status_code=200, headers={"Content-Type": "binary/octet-stream"}, url=args["url"])
            response.iter_content.return_value = [payload]
            with patch("requests.get", return_value=nullcontext(response)):
                info = json.loads(registry.execute("download_to_job", args))
            self.assertEqual(info["ok"], payload == good)
            self.assertEqual(info.get("md5_verified", False), payload == good)
            self.assertEqual(destination.read_bytes(), good)

    def test_measured_marks_cannot_be_claimed_as_author_data(self):
        path = self.work / "target.png"
        Image.new("RGB", (12, 10)).save(path)
        data = {"final_answer": "STATUS: SOURCE_READY\nINPUT_MODE: PUBLISHED_GEOMETRY"}
        def issue():
            return stage_issue("stage1_discovery", self.work.parent, data)
        self.assertIn("disabled", issue())
        data["allow_published_geometry"] = True
        self.assertIn("APPROXIMATE", issue())
        data["final_answer"] = "STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION\nINPUT_MODE: PUBLISHED_GEOMETRY"
        self.assertIn("calibration", issue())
        measure_panel(self.work, path)
        self.assertFalse(issue())
