import csv
import gzip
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

    def _table_receipt(self, state, name, text, **override):
        path = self.work / name
        data = text.encode("utf8")
        if name.endswith(".gz"):
            data = gzip.compress(data)
        path.write_bytes(data)
        record = {"ok": True, "file_path": str(path.resolve()), "size_bytes": len(data),
                  "sha256": hashlib.sha256(data).hexdigest()}
        state.observe("download_to_job", {"url": "https://example.org/" + name},
                      json.dumps({**record, **override}))
        return path

    def test_recheck_pairs_existing_verified_downloads_without_claiming_equivalence(self):
        state = SourceRecovery()
        ids = ["lib_11", "lib_21", "lib_12", "lib_22"]
        table = "\t" + "\t".join(ids) + "\n" + "".join(f"Feature{i}\t1\t2\t3.5\t4e-3\n" for i in range(13))
        matrix = self._table_receipt(state, "measurements.txt.gz", table)
        titles = "".join(f"!Sample_title = {k} group{i%2}\n" for i, k in enumerate(ids))
        info = self._table_receipt(state, "study_family.soft.gz", titles)
        answer = "STATUS: BLOCKED\nBLOCKER: MISSING_EVIDENCE"
        message = state.hint(self.work.resolve(), False, answer)
        self.assertIn("APPROXIMATE_PUBLIC_RECONSTRUCTION", message)
        self.assertIn("仅缺少", message)
        self.assertIn('"matched_columns": 4', message)
        self.assertIn('"numeric_rows": 13', message)
        self.assertIn(matrix.name, message)
        self.assertIn(info.name, message)
        self.assertNotIn("Feature", message)
        self.assertNotIn("lib_11", message)
        self.assertNotIn("AUTHOR_EXACT", message)
        self.assertNotIn("measure_published_panel", message)
        for reason in ("PANEL_MISMATCH", "ACCESS", ""):
            self.assertFalse(state.hint(self.work.resolve(), False, "BLOCKER: " + reason))
        initial = info.read_bytes()
        info.write_bytes(initial[:-1] + bytes([initial[-1] ^ 1]))
        self.assertFalse(state.hint(self.work.resolve(), False, answer))
        info.write_bytes(initial)
        self.assertTrue(state.hint(self.work.resolve(), False, answer))
        matrix.unlink()
        self.assertFalse(state.hint(self.work.resolve(), False, answer))

    def test_untrusted_ambiguous_and_unmatched_matrices_do_not_create_a_route(self):
        answer = "BLOCKER: MISSING_EVIDENCE"
        ids = ["sA", "sB", "sC", "sD"]
        table = "gene," + ",".join(ids) + "\n" + "".join(f"feature{i},2,3,4,5\n" for i in range(12))
        sheet = "sample_id\tcohort\n" + "".join(f"{k}\t{i%2}\n" for i, k in enumerate(ids))

        def hint(raw=table, meta=sheet, **patches):
            state = SourceRecovery()
            self._table_receipt(state, "matrix.csv", raw, **patches)
            self._table_receipt(state, "groups.tsv", meta)
            return state.hint(self.work.resolve(), False, answer)

        self.assertIn("paired_downloads", hint())
        self.assertFalse(hint(meta=sheet.replace("sB", "sBB")))
        self.assertFalse(hint(meta=sheet + "sB\t0\n"))
        self.assertFalse(hint(meta=sheet.replace("sample_id", "remarks")))
        self.assertFalse(hint(raw=table.replace("sA", "sD")))
        self.assertFalse(hint(raw=table.replace(",3,", ",NaN,")))
        self.assertFalse(hint(raw=table + "partial\t1\n"))
        self.assertFalse(hint(raw=table.replace("feature4,2,3,4,5\n", "")))
        self.assertFalse(hint(sha256="0"*64))
        self.assertFalse(hint(ok=False))
        self.assertFalse(hint(file_path=str((self.work / "matrix.csv").relative_to(self.work))))
        self.assertFalse(hint(size_bytes=True))
        self.assertFalse(hint(size_bytes=(16 << 20) + 1))
        outside = self.root / "outside.csv"
        outside.write_text(table, encoding="utf8", newline="")
        self.assertFalse(hint(file_path=str(outside.resolve())))

    def test_local_measurements_can_earn_only_one_recheck_and_never_force_a_pass(self):
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        calls = []

        def decide(task, **kwargs):
            calls.append(task)
            if len(calls) == 1:
                matrix = "feature,S1,S2,S3,S4\n" + "".join(f"f{i},1,2,3,4\n" for i in range(20))
                self._table_receipt(agent._recovery, "matrix.csv", matrix)
                self._table_receipt(agent._recovery, "samples.csv", "sample_id,group\nS1,A\nS2,A\nS3,B\nS4,B\n")
            return {"status": "completed", "steps_used": 1,
                    "final_answer": "STATUS: BLOCKED\nBLOCKER: MISSING_EVIDENCE"}

        agent.chat_turn = decide
        report = agent.run_staged_reproduction("paper", "Fig. 4f", "demo", verbose=False)
        self.assertEqual(len(calls), 2)
        self.assertIn("paired_downloads", calls[1])
        self.assertIn("已下载材料", calls[1])
        self.assertEqual(report["overall_status"], "BLOCKED")
        self.assertEqual(report["stages"]["stage1_discovery"]["issue"], "MISSING_EVIDENCE")
        self.assertEqual(sum(r["event"] == "source_recovery" for r in report["budget"]["events"]), 1)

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

    def test_pdf_measurement_preserves_full_intersecting_labels_and_image_transform(self):
        pdf = self.work / "embedded.pdf"
        image = BytesIO()
        Image.new("RGB", (10, 5), "blue").save(image, "PNG")
        with pymupdf.open() as doc:
            page = doc.new_page(width=240, height=160)
            page.insert_text((15, 30), "visible label", fontsize=8)
            page.insert_text((16, 115), "other label", fontsize=12)
            xref = page.insert_image(pymupdf.Rect(50, 40, 110, 70), stream=image.getvalue())
            page.insert_image(pymupdf.Rect(140, 110, 200, 140), xref=xref)
            page.set_rotation(90)
            doc.save(pdf)
        result, _ = measure_panel(self.work, pdf, clip=[30, 20, 105, 80])
        def single_row(key):
            self.assertEqual(result[key]["rows"], 1)
            with (self.work / result[key]["path"]).open(encoding="utf-8") as stream:
                return next(csv.DictReader(stream, delimiter="\t"))
        label = single_row("label_positions")
        self.assertEqual(label["text_excerpt"], "visible label")
        self.assertEqual([float(label[k]) for k in ("origin_x", "origin_y", "size_pt")], [15, 30, 8])
        placement = single_row("image_placements")
        self.assertEqual(int(placement["xref"]), xref)
        self.assertEqual([float(placement[k]) for k in ("width_px", "height_px", *"abcdef")],
                         [10, 5, 60, 0, 0, 30, 50, 40])

    def test_contrast_reports_faint_rows_lost_at_an_absolute_cutoff(self):
        png = self.work / "bands.png"
        image = Image.new("RGB", (10, 8), "white")
        image.putpixel((2, 3), (224, 255, 255))
        image.putpixel((2, 5), (255, 138, 255))
        image.putpixel((4, 5), (255, 255, 253))
        image.save(png)
        result, _ = measure_panel(self.work, png, background="#FFFFFF", clip=[2, 2, 9, 7], tolerance=35)
        with (self.work / result["row_contrast"]["path"]).open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        self.assertEqual([(float(row["y_center"]), float(row["discarded_fraction"])) for row in rows],
                         [(3.5, 1), (5.5, 0.5)])
        self.assertEqual(float(rows[0]["contrast_p50"]), 31)

    def test_commentary_files_are_not_recommended_as_target_evidence(self):
        xml = """<article article-type="discussion"><front><article-meta>
          <article-id pub-id-type="doi">10.1234/reply</article-id>
          <self-uri content-type="pdf" href="https://example.org/reply.pdf"/>
          </article-meta></front><body><p>The original report is 10.1234/study.</p></body></article>"""
        evidence = _parse_epmc_xml(xml)
        self.assertEqual(evidence["source_article_type"], "discussion")
        state = SourceRecovery(paper_query="https://doi.org/10.1234/STUDY")
        state.observe("extract_paper_sources", {}, json.dumps(evidence))
        self.assertFalse(state.hint(self.work, False))
        state = SourceRecovery(paper_query="10.1234/reply")
        state.observe("extract_paper_sources", {}, json.dumps(evidence))
        self.assertIn("reply.pdf", state.hint(self.work, False))
        state = SourceRecovery(paper_query="10.1234/study")
        evidence["source_article_type"] = "preprint"
        state.observe("extract_paper_sources", {}, json.dumps(evidence))
        self.assertIn("reply.pdf", state.hint(self.work, False))

    def test_recovery_skips_other_articles_thumbnails_but_keeps_related_repositories(self):
        base = "https://media.springernature.com/img/art%3A10.1234%2F"
        own = base + "paper/MediaObjects/figure.png"
        other = base + "other/MediaObjects/thumbnail.png"
        repo = "https://github.com/group/analysis"
        state = SourceRecovery(paper_query="10.1234/paper")
        state.observe("fetch_url", {}, json.dumps({"code_and_data_urls": [other, own, repo]}))
        links = {item["url"] for item in state.remaining(self.work, True)["untried_links"]}
        self.assertEqual(links, {own, repo})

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

    def test_open_repository_landings_remain_available_after_a_pdf_fails(self):
        state = SourceRecovery()
        landing, pdf = "https://archive.test/work", "https://archive.test/work.pdf"
        state.observe("search_preprint_and_oa", {}, json.dumps({"openalex": {"locations": [
            {"is_oa": True, "pdf_url": pdf, "landing_page_url": landing},
            {"is_oa": False, "landing_page_url": "https://journal.test/subscription"},
        ]}}))
        state.observe("fetch_url", {"url": pdf}, '{"ok":false,"access_status":"not_found"}')
        state.observe("resolve_paper_metadata", {}, json.dumps({"best_match": {
            "article_fulltext_links": [{"url": landing}, {"url": "https://pmc.test/page"}]}}))
        self.assertEqual([r["url"] for r in state.remaining(self.work, False)["untried_links"]],
                         [landing, "https://pmc.test/page"])
        self.assertEqual(state.leads[landing][1]["kind"], "oa_landing")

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

    def test_geo_full_record_deduplicates_query_order_without_hiding_other_series(self):
        state = SourceRecovery()
        result = json.dumps({"accessions": {"GEO": ["GSE4321", "GSE5678"]}})
        state.observe("extract_paper_sources", {}, result)
        prefix = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?"
        state.observe("fetch_url", {"url": prefix + "acc=GSE5678&targ=self&view=brief&form=text"},
                      '{"ok":true}')
        state.observe("download_to_job", {"url": prefix + "view=full&targ=self&acc=gse4321&form=text"},
                      '{"ok":true,"size_bytes":200}')
        state.observe("extract_paper_sources", {}, result)
        route, = state.remaining(self.work, False)["untried_links"]
        self.assertIn("acc=GSE5678", route["url"])
        self.assertIn("form=text", route["url"])
        self.assertIn("view=full", route["url"])

    def test_structured_blocker_never_treats_an_unverified_mismatch_as_recoverable(self):
        from agent.source_recovery import source_blocker
        state = SourceRecovery()
        state.observe("fetch_url", {}, '{"article_pdf_links":[{"url":"https://test.org/paper.pdf"}]}')
        answer = "**STATUS: BLOCKED**\n**BLOCKER：** PANEL_MISMATCH"
        self.assertEqual(source_blocker(answer), "PANEL_MISMATCH")
        self.assertFalse(state.hint(self.work, True, answer))
        self.assertFalse(source_blocker("BLOCKER: custom private text"))
        self.assertEqual(source_blocker("REASON: missing_evidence"), "MISSING_EVIDENCE")

    def test_organization_homepages_do_not_compete_with_deposits_or_project_links(self):
        article = _parse_epmc_xml("""<article><body><p>Data at 10.5281/
        zenodo. 12345, accession OMIX123456。软件 https://github.com/example/research/tree/main.
        Links https://github.com/example/ https://github.com/topics/climate</p></body></article>""")
        state = SourceRecovery()
        state.observe("extract_paper_sources", {}, json.dumps(article))
        self.assertEqual([r["url"] for r in state.remaining(self.work, False)["untried_links"]], [
            "https://zenodo.org/api/records/12345", "https://github.com/example/research/tree/main",
            "https://ngdc.cncb.ac.cn/omix/release/OMIX123456",
        ])

    def test_narrow_repo_search_is_available_once_after_title_search(self):
        article = _parse_epmc_xml("""<article><body><p>We introduce SkyBand.
            The SkyBand package estimates surface temperatures.</p></body></article>""",
            source_url="https://research.test/a.xml")
        query = "skyband in:name,description,readme"
        for tool, args, result in [
            ("search_github_repos", {"query": '"SkyBand" in:name,description,readme'}, {"count": 0}),
            ("search_github_repos", {"query": "other"}, {"http_status": 429}),
            ("clone_github_repo", {}, {"clone_success": True}),
        ]:
            state = SourceRecovery()
            state.observe("search_github_repos", {"query": "SkyBand Climate Smith"}, '{"count":0}')
            state.observe("extract_paper_sources", {}, json.dumps(article))
            self.assertIn(query, state.hint(self.work, False))
            state.observe(tool, args, json.dumps(result))
            self.assertFalse(state.hint(self.work, False))

    def test_user_panel_can_be_measured_once_when_geometry_is_allowed(self):
        name = "provided_panel.png"
        Image.new("RGB", (10, 6), "blue").save(self.work / name)
        state = SourceRecovery()
        self.assertFalse(state.hint(self.work, False))
        self.assertIn(name, state.hint(self.work, True))
        state.observe("measure_published_panel", {}, json.dumps({"ok": True, "source": name}))
        self.assertFalse(state.hint(self.work, True))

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
            self.assertEqual(report["stages"]["stage1_discovery"]["issue"], "ACCESS")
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

    def test_resume_keeps_original_request_and_is_removed_after_success(self):
        state = SourceRecovery()
        source = "https://test.org/download?id=7#page=2"
        resolved = "https://files.test.org/paper.pdf"
        args = {"url": source, "rel_path": "jobs/demo/_work/paper.pdf", "max_mb": 256}
        state.observe("extract_paper_sources", {}, json.dumps({
            "article_pdf_links": [{"url": source}, {"url": resolved}]}))
        state.observe("download_to_job", args, json.dumps({
            "ok": False, "url": resolved, "partial_bytes": 4096, "resumable": True, "retryable": True}))
        route, = state.remaining(self.work, False)["untried_links"]
        self.assertEqual(route, {**args, "kind": "resume_download", "action": "download_to_job",
                                 "partial_bytes": 4096})
        self.assertIn("续传一次", state.hint(self.work, False))
        state.observe("download_to_job", args, json.dumps({"ok": True, "url": resolved}))
        state.observe("fetch_url", {"url": source}, json.dumps({
            "source_url": resolved, "access_status": "binary_file"}))
        self.assertFalse(state.hint(self.work, False))

    def test_interrupted_transfer_gets_only_one_resume_even_after_rediscovery(self):
        state = SourceRecovery()
        args = {"url": "https://test.org/a.zip", "rel_path": "demo/_work/a.zip"}
        for n in (1, 2, 3):
            state.observe("download_to_job", args, json.dumps({
                "ok": False, "resumable": True, "partial_bytes": 4096 * n,
                "error": "Download interrupted (ChunkedEncodingError). Retry the same URL and path."}))
            state.observe("extract_paper_sources", {}, json.dumps({
                "supplementary_candidates": [{"url": args["url"], "matches_figure": True}]}))
            self.assertEqual(bool(state.hint(self.work, False)), n == 1)

    def test_no_resume_hint_for_invalid_or_non_retryable_partial_files(self):
        args = {"url": "https://test.org/a.pdf", "rel_path": "demo/_work/a.pdf"}
        legacy = {"ok": False, "partial_bytes": 420, "resumable": True,
                  "error": "Incomplete file. Repeat the same download request."}
        for change in ({"retryable": False}, {"partial_bytes": 0}, {"partial_bytes": True},
                       {"resumable": False}, {"error": "File exceeds max_mb."},
                       {"error": "Received an HTML page instead of the requested file."}):
            with self.subTest(change=change):
                state = SourceRecovery()
                state.observe("download_to_job", args, json.dumps({**legacy, **change}))
                self.assertFalse(state.hint(self.work, False))

    def test_resume_hint_completes_the_original_partial_download(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        state = SourceRecovery()
        args = {"url": "https://test.org/data#part", "rel_path": "demo/_work/table.csv"}
        first = Mock(status_code=200, url=args["url"], headers={"ETag": '"v1"', "Content-Length": "6"})
        first.iter_content.return_value = [b"id\n"]
        last = Mock(status_code=206, url=args["url"], headers={"ETag": '"v1"', "Content-Range": "bytes 3-5/6"})
        last.iter_content.return_value = [b"10\n"]
        with patch("requests.get", side_effect=[nullcontext(first), nullcontext(last)]) as get:
            state.observe("download_to_job", args, registry.execute("download_to_job", args))
            route, = state.remaining(self.work, False)["untried_links"]
            retry = {key: route[key] for key in ("url", "rel_path")}
            receipt = registry.execute(route["action"], retry)
            state.observe(route["action"], retry, receipt)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=3-")
        self.assertEqual(json.loads(receipt)["resumed_from"], 3)
        self.assertEqual((self.work / "table.csv").read_bytes(), b"id\n10\n")
        self.assertFalse(state.hint(self.work, False))

    def test_resume_uses_the_archive_request_that_created_the_checkpoint(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        registry._paper_evidence[("record",)] = {"pmcid": "PMC111"}
        state = SourceRecovery()
        original = "https://pmc.ncbi.nlm.nih.gov/articles/PMC111/bin/table.csv"
        mirror = "https://www.ebi.ac.uk/biostudies/files/S-EPMC111/table.csv"
        args = {"url": original, "rel_path": "demo/_work/local.csv", "max_mb": 3}
        archive = {"url": mirror, "file": "table.csv", "pmcid": "PMC111", "doi": "10.1234/sample"}
        denied = Mock(status_code=403, url=original)
        part = Mock(status_code=200, url=mirror, headers={"Content-Length": "6", "ETag": '"r1"'})
        part.iter_content.return_value = [b"id\n"]
        tail = Mock(status_code=206, url=mirror, headers={"Content-Range": "bytes 3-5/6", "ETag": '"r1"'})
        tail.iter_content.return_value = [b"10\n"]
        with patch("agent.react_tool_agent.listed_pmc_attachment", return_value=archive) as lookup, \
                patch("requests.get", side_effect=[nullcontext(a) for a in (denied, part, tail)]) as http:
            observation = registry.execute("download_to_job", args)
            self.assertEqual(json.loads(observation)["resume_url"], mirror)
            self.assertFalse((self.work / "local.csv").exists())
            state.observe("download_to_job", args, observation)
            route, = state.remaining(self.work, False)["untried_links"]
            self.assertEqual(route, {**args, "url": mirror, "kind": "resume_download",
                                     "action": "download_to_job", "partial_bytes": 3})
            retry = {key: route[key] for key in ("url", "rel_path", "max_mb")}
            receipt = registry.execute(route["action"], retry)
            state.observe(route["action"], retry, receipt)
        self.assertEqual([r.args[0] for r in http.call_args_list], [original, mirror, mirror])
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(http.call_args.kwargs["headers"]["Range"], "bytes=3-")
        self.assertEqual(http.call_args.kwargs["headers"]["If-Range"], '"r1"')
        self.assertEqual(json.loads(receipt)["resumed_from"], 3)
        self.assertEqual((self.work / "local.csv").read_bytes(), b"id\n10\n")
        self.assertFalse(state.hint(self.work, False))

    def test_archive_failure_cannot_redirect_a_resume_or_offer_it_twice(self):
        original = {"url": "https://example.org/source.csv", "rel_path": "demo/_work/local.csv"}
        archive = "https://www.ebi.ac.uk/biostudies/files/S-EPMC111/table.csv"
        receipt = {"ok": False, "archive_match": {"url": archive}, "partial_bytes": 70,
                   "resumable": True, "retryable": True, "resume_url": archive}
        for update in ({"resume_url": "https://example.org/other.csv"}, {"retryable": False},
                       {"resume_url": None}, {"partial_bytes": 0}):
            state = SourceRecovery()
            state.observe("download_to_job", original, json.dumps({**receipt, **update}))
            self.assertFalse(state.hint(self.work, False))
        state = SourceRecovery()
        state.observe("download_to_job", original, json.dumps(receipt))
        self.assertIn("resume_download", state.hint(self.work, False))
        state.observe("download_to_job", original, json.dumps(receipt))
        self.assertFalse(state.hint(self.work, False))
