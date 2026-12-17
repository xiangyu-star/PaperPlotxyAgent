"""Offline regression cases for evidence routing, stage gates and release replay."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from PIL import Image
from agent.react_tool_agent import (
    ReActToolAgent, build_default_registry, replay_archive, stage_issue, visual_issue,
)
from agent.step_budget import StepBudget
from tools.literature_resolver import _parse_epmc_xml
from tools.repo_scanner import scan_repository


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".agents/skills/paper-figure-reproduction-backend/scripts"


class ReproductionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.case = self.root / "jobs/test"
        self.work = self.case / "_work"
        self.work.mkdir(parents=True)
        self.package = self.case / "package"

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    @patch("agent.react_tool_agent.extract_paper_sources")
    def test_direct_jats_byline_checks_an_attribution_before_scaffolding(self, extract, create):
        registry = build_default_registry(self.root)
        registry.active_work = self.work.resolve()
        registry.paper_query = "https://doi.org/10.12345/study"
        doi = "10.12345/study"
        xml = """<article><front><article-meta><article-id pub-id-type="doi">10.12345/STUDY</article-id>
            <title-group><article-title>Sample <italic>title</italic></article-title></title-group>
            <contrib-group><contrib contrib-type="editor"><name><surname>Editor</surname></name></contrib>
            <contrib contrib-type="author"><name><surname>de Silva</surname></name></contrib></contrib-group>
            </article-meta></front><body/><back><ref-list><contrib contrib-type="author">
            <name><surname>Smith</surname></name></contrib></ref-list></back></article>"""
        extract.return_value = _parse_epmc_xml(xml.replace("STUDY", "OTHER"))
        registry.execute("extract_paper_sources", {"doi": "10.12345/other"})
        self.assertFalse(registry.resolved_citation)
        extract.return_value = _parse_epmc_xml(xml)
        registry.execute("extract_paper_sources", {"doi": doi})
        self.assertEqual(registry.resolved_citation.get("first_surname"), "de Silva")
        self.assertEqual(registry.resolved_citation["title"], "Sample title")
        args = dict(case_name="test", doi=doi, panel="3", plot_family="line")
        res = json.loads(registry.execute("scaffold_backend_case", dict(args, paper="Smith et al., Journal")))
        self.assertFalse(res["passed"])
        self.assertEqual(res["first_surname"], "de Silva")
        create.assert_not_called()
        create.return_value = dict(returncode=0, passed=True, stdout="", stderr="")
        for title in ("de Silva et al. (2024)", "Sample title"):
            self.assertTrue(json.loads(registry.execute("scaffold_backend_case", dict(args, paper=title)))["passed"])
        self.assertEqual(create.call_count, 2)
        for text in [xml.replace("contrib-type=\"author\"", "contrib-type=\"editor\""),
                     xml.replace("<name><surname>de Silva</surname></name>", "<collab>Team</collab>"),
                     xml.replace("10.12345/STUDY", ""), xml.replace("de Silva", "x / y")]:
            self.assertNotIn("source_first_surname", _parse_epmc_xml(text))

    def test_same_number_different_families(self):
        (self.work / "analysis.R").write_text(
            "# Figure 8B\n# Fig. S8B\n# Extended Data Fig. 8b\n# Fig 8c\n# Fig 18b\n"
        )
        (self.work / "matrix.csv.gz").touch()
        for query, expected in [("Fig8b", [1]), ("Supplementary Figure 8b", [2]),
                                ("EDFig8b", [3]), ("Figure 8", [1, 4]), ("Figure 2A", [])]:
            with self.subTest(query):
                scan = scan_repository(self.work, query)
                self.assertEqual([x["line_number"] for x in scan["figure_term_matches"]], expected)
                self.assertEqual(len(scan["data_files"]), 1)

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    @patch("agent.react_tool_agent.resolve_paper_metadata")
    def test_verified_citation_and_source_boundary_reach_scaffold_and_resume(self, resolve, create):
        doi = "10.55555/study"
        resolve.side_effect = [
            dict(found=True, best_match=dict(doi=doi.upper(), authors=["Lead Author", "Co Author"],
                                            journal="Synthetic", year="2024", abstract_excerpt="omit me")),
            dict(found=True, best_match=dict(doi="10.55555/other", authors=["Unrelated"])),
        ]
        create.return_value = dict(returncode=0, passed=True, stdout="", stderr="")
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        prompts = []

        def turn(task, verbose=False):
            if agent._budget.stage == "stage1_discovery":
                for query in (doi, "10.55555/other"):
                    agent.registry.execute("resolve_paper_metadata", {"query": query})
                answer = "STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION\nPublished summary only."
            else:
                prompts.append(task)
                agent.registry.execute("scaffold_backend_case", dict(
                    case_name="test", paper="Synthetic", doi=doi, panel="4", plot_family="line"))
                answer = "STATUS: BLOCKED\nBLOCKER: MISSING_EVIDENCE"
            return dict(status="completed", steps_used=1, final_answer=answer, trace=[])

        with patch.object(agent, "chat_turn", side_effect=turn), patch(
                "agent.react_tool_agent.stage_issue", side_effect=lambda name, *_:
                "" if name == "stage1_discovery" else "not ready"):
            for resume in (False, True):
                report = agent.run_staged_reproduction("https://doi.org/" + doi, "Figure 4", "test",
                                                       resume=resume, verbose=False)
                self.assertEqual(report["overall_status"], "BLOCKED")
                data = report["stages"]["stage1_discovery"]["resolved_citation"]
                self.assertEqual(data["first_author"], "Lead Author")
                self.assertNotIn("abstract_excerpt", data)
                self.assertIn("Lead Author", prompts[-1])
                self.assertNotIn("Unrelated", prompts[-1])
                args = create.call_args.args[0]
                self.assertEqual(args[args.index("--status") + 1], "APPROXIMATE_PUBLIC_RECONSTRUCTION")
                self.assertFalse(agent.registry.resolved_citation)
                self.assertFalse(agent.registry.discovery_status)
        self.assertEqual(resolve.call_count, 2)
        self.assertEqual(create.call_count, 2)

    def test_tool_inherits_figure_and_separates_possible_alias(self):
        for name in ("Fig8b.R", "Fig.s8b.R", "EDFig8b.R"):
            (self.work / name).touch()
        provider = Mock()
        provider.chat_with_tools.side_effect = [
            {"role": "assistant", "tool_calls": [{"id": "1", "function": {
                "name": "scan_local_repo", "arguments": json.dumps({"repo_path": str(self.work)})}}]},
            {"role": "assistant", "content": "STATUS: BLOCKED"},
        ]
        agent = ReActToolAgent(project_root=self.root, provider=provider)
        result = agent.run_staged_reproduction("paper", "Extended Data Figure 8b", "test", verbose=False)
        self.assertEqual(result["overall_status"], "BLOCKED")
        obs = json.loads(next(m["content"] for m in agent.messages if m["role"] == "tool"))
        self.assertEqual(obs["figure_hint_file_matches"], ["EDFig8b.R"])
        self.assertEqual(obs["possible_supplement_aliases"], ["Fig.s8b.R"])
        self.assertEqual(agent._active_figure, "")

    def test_optional_user_panel_is_not_an_input_table_or_blind_checkpoint(self):
        image = self.root / "selected.jpg"
        Image.new("RGB", (60, 64), "red").save(image)
        provider = Mock()
        provider.chat_with_tools.return_value = {"role": "assistant", "content": "STATUS: BLOCKED"}
        agent = ReActToolAgent(project_root=self.root, provider=provider)
        result = agent.run_staged_reproduction("paper", "Figure 7", "test", source_panel=str(image), verbose=False)
        info = result["source_panel"]
        self.assertEqual(info["sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
        self.assertNotIn("selected.jpg", str(result))
        self.assertFalse(agent._source_panel)
        self.assertIn("verified source", stage_issue("stage1_discovery", self.case,
                                                    {"final_answer": "STATUS: SOURCE_READY"}))
        with self.assertRaisesRegex(ValueError, "same --source-panel"):
            agent.run_staged_reproduction("paper", "Figure 7", "test", resume=True, verbose=False)
        Image.new("RGB", (60, 64), "blue").save(image)
        with self.assertRaisesRegex(ValueError, "differs"):
            agent.run_staged_reproduction("paper", "Figure 7", "test", source_panel=str(image),
                                          resume=True, verbose=False)

    def test_article_assisted_discovery_searches_a_task_copy_and_preserves_the_receipt(self):
        import pymupdf

        source = self.root / "author manuscript.pdf"
        with pymupdf.open() as doc:
            doc.new_page().insert_text((30, 40), "Synthetic article 10.55555/example")
            doc.new_page().insert_text((30, 40), "Figure S4. Site map. (E) Surface temperature.")
            doc.save(source)
        provider = Mock()
        provider.chat_with_tools.side_effect = [
            {"role": "assistant", "tool_calls": [{"id": "1", "function": {
                "name": "read_local_pdf", "arguments": json.dumps({
                    "file_path": "jobs/test/_work/provided_article.pdf", "search_query": "Fig. S4E"})}}]},
            {"role": "assistant", "content": "STATUS: BLOCKED\nBLOCKER: ACCESS"},
        ]
        agent = ReActToolAgent(project_root=self.root, provider=provider)
        result = agent.run_staged_reproduction("10.55555/example", "Fig. S4E", "test",
                                               source_pdf=str(source), verbose=False)
        self.assertEqual(result["source_pdf"]["pages"], 2)
        self.assertNotIn(source.name, str(result))
        prompt = next(m["content"] for m in agent.messages if m["role"] == "user")
        self.assertIn("provided_article.pdf", prompt)
        observation = json.loads(next(m["content"] for m in agent.messages if m["role"] == "tool"))
        self.assertEqual(observation["figure_page_candidates"][0]["page"], 2)
        self.assertEqual(agent.registry.paper_query, "")
        with self.assertRaisesRegex(ValueError, "same --source-pdf"):
            agent.run_staged_reproduction("10.55555/example", "Fig. S4E", "test", resume=True, verbose=False)

    def test_directory_context_and_notebook_outputs(self):
        folder = self.work / "Extended_Data_Figures"
        folder.mkdir()
        script = folder / "Fig.s8b_example.R"
        script.write_text("# Fig.S8b")
        notebook = self.work / "analysis.ipynb"
        notebook.write_text(json.dumps({"cells": [
            {"cell_type": "code", "source": ["# Figure 8B"], "outputs": [{"text": "Figure S8b"}]}
        ]}))
        matches = scan_repository(self.work, "Extended Data Fig 8B")
        self.assertEqual(matches["figure_file_matches"], [str(script.relative_to(self.work))])
        self.assertEqual(len(matches["figure_term_matches"]), 1)
        supplement = scan_repository(self.work, "Figure S8B")
        self.assertFalse(supplement["figure_file_matches"])
        self.assertFalse(supplement["figure_term_matches"])
        main = scan_repository(self.work, "Figure 8B")
        self.assertEqual(main["figure_term_matches"][0]["cell_number"], 1)

    def test_audit_handles_relative_outputs_and_attached_math(self):
        import runpy
        audit = runpy.run_path(str(SCRIPTS / "audit_package.py"))
        self.assertEqual(audit["_output_names"](["example_output/preview.png", "preview.pdf"]),
                         {"preview.pdf", "preview.png"})
        self.assertNotEqual(audit["_output_names"](["../preview.png"]), {"preview.png"})
        line = {"dir": (0, -1), "spans": [
            {"text": "log", "size": 6, "origin": (10, 20)},
            {"text": "10", "size": 4.2, "origin": (11.7, 12)}]}
        self.assertEqual(audit["_body_sizes"](line), [6])
        line["spans"][1]["origin"] = (10, 12)
        self.assertEqual(audit["_body_sizes"](line), [6, 4.2])
        line["spans"] = line["spans"][1:]
        self.assertEqual(audit["_body_sizes"](line), [4.2])

    def test_pdf_rotated_matrix_precision_does_not_mask_small_plain_text(self):
        import runpy
        sizes = runpy.run_path(str(SCRIPTS / "audit_package.py"))["_body_sizes"]
        for direction, measured, expected in [
            ((.6, .8), 3.99682, 4.0), ((.6, .8), 3.989, 3.99),
            ((.6, .8), 4.496, 4.5), ((0, 1), 3.99682, 3.99682),
            ((1, 0), 4.496, 4.496)
        ]:
            self.assertEqual(sizes({"dir": direction, "spans": [{"text": "T", "size": measured}]}),
                             [expected])

    def test_html_highlighter_grammar_does_not_hide_real_placeholders(self):
        import runpy
        find = runpy.run_path(str(SCRIPTS / "audit_package.py"))["_unresolved_placeholder"]
        lib = '<script>hljs.registerLanguage("php", "__FILE__ __LINE__ __DATA__ __END__")</script>'
        self.assertEqual(find(lib, True), "")
        self.assertEqual(find(lib, False), "__FILE__")
        self.assertEqual(find(lib + "<p>__DATA__</p>", True), "__DATA__")
        self.assertEqual(find(lib + '<script>let t = "__FILE__"</script>', True), "__FILE__")
        self.assertEqual(find(lib.replace("__LINE__", "__MISSING_TITLE__"), True), "__MISSING_TITLE__")
        self.assertEqual(find('<img alt="__TITLE__">' + lib, True), "__TITLE__")

    def test_detached_pdf_runs_require_a_geometrically_attached_symbol(self):
        import runpy
        sizes = runpy.run_path(str(SCRIPTS / "audit_package.py"))["_block_body_sizes"]
        base = {"dir": (1, 0), "spans": [{"text": "X", "size": 6, "origin": (4, 12),
                                         "bbox": (4, 7, 8, 13)}]}
        glyph = {"text": "–/–", "size": 4, "origin": (7.8, 9)}
        mark = {"dir": (1, 0), "spans": [glyph]}
        self.assertEqual(sizes({"lines": [mark, base]}), [6])
        self.assertEqual(sizes({"lines": [base, mark]}), [6])
        self.assertEqual(sizes({"lines": [mark]}), [4])
        for changed in ({"text": "2"}, {"text": "note"}, {"text": "**"},
                        {"origin": (10, 9)}, {"origin": (8, 12)}, {"origin": (8, 5)}):
            other = dict(mark, spans=[dict(glyph, **changed)])
            self.assertEqual(sizes({"lines": [base, other]}), [6, 4])
        base["dir"] = mark["dir"] = (0, -1)
        glyph.update(text="−1", origin=(1, 7))
        self.assertEqual(sizes({"lines": [mark, base]}), [6])
        base["spans"][0]["text"] = "10"
        self.assertEqual(sizes({"lines": [mark, base]}), [4, 6])

    def test_skill_reference_manifest_and_pagination(self):
        from skills_runtime.backend_skill_bridge import BackendSkillBridge
        bridge = BackendSkillBridge(ROOT)
        self.assertEqual(bridge.info()["missing_references"], [])
        registry = build_default_registry(ROOT)
        pages = []
        offset = 0
        while offset is not None:
            page = json.loads(registry.execute("get_skill_guidance", {"stage": "manuals", "offset": offset}))
            pages.append(page["guidance_excerpt"])
            offset = page["next_offset"]
        self.assertEqual(len(pages), 1)
        long_text = "rule " * 12000
        with patch.object(BackendSkillBridge, "build_stage_prompt", return_value=long_text):
            page = json.loads(registry.execute("get_skill_guidance", {"stage": "manuals"}))
            self.assertTrue(page["truncated"])
            last = json.loads(registry.execute("get_skill_guidance",
                                               {"stage": "manuals", "offset": page["next_offset"]}))
            self.assertIsNone(last["next_offset"])
            self.assertEqual(page["guidance_excerpt"] + last["guidance_excerpt"], long_text)
        self.assertEqual("".join(pages), bridge.build_stage_prompt("manuals"))
        self.assertIn("gsea-report-alignment.md", "".join(pages))
        with self.assertRaises(FileNotFoundError):
            BackendSkillBridge(self.root).build_stage_prompt("manuals")

    def test_pipeline_process_lock_and_abrupt_exit(self):
        from tools.pipeline_status import pipeline_session, pipeline_status
        self.assertEqual(pipeline_status(self.work)["status"], "UNTRACKED")
        with pipeline_session(self.work) as record:
            record(stage="stage2_reconstruction", step=3, tool="run_job_script")
            with self.assertRaises(RuntimeError), pipeline_session(self.work):
                pass
            status = pipeline_status(self.work)
            self.assertTrue(status["active"])
            self.assertEqual(status["step"], 3)
            record(status="BLOCKED")
        self.assertFalse(pipeline_status(self.work)["active"])
        self.assertEqual(pipeline_status(self.work)["status"], "BLOCKED")
        command = ("import os,sys; from pathlib import Path; "
                   "from tools.pipeline_status import pipeline_session; "
                   "ctx=pipeline_session(Path(sys.argv[1])); ctx.__enter__(); os._exit(23)")
        proc = subprocess.run([sys.executable, "-B", "-c", command, str(self.work)], cwd=ROOT)
        self.assertEqual(proc.returncode, 23)
        self.assertEqual(pipeline_status(self.work)["status"], "INTERRUPTED")
        with pipeline_session(self.work) as record:
            record(status="COMPLETED")
        self.assertEqual(pipeline_status(self.work)["status"], "COMPLETED")

    def test_windows_subprocess_unicode(self):
        from skills_runtime.backend_skill_bridge import BackendSkillBridge
        bridge = BackendSkillBridge(self.root)
        path = bridge.skill_dir / "scripts/unicode_test.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("print('刻度 −3 ≤ α')", encoding="utf-8")
        registry = build_default_registry(self.root)
        script = self.work / "unicode_job.py"
        script.write_bytes(path.read_bytes())
        with patch.dict("os.environ", {"PYTHONIOENCODING": "cp1250"}):
            result = bridge._run_script("unicode_test.py", [])
            self.assertEqual(result["stdout"].strip(), "刻度 −3 ≤ α")
            data = json.loads(registry.execute("run_job_script", {"script_path": str(script)}))
            self.assertEqual(data["stdout"].strip(), "刻度 −3 ≤ α")

    def test_job_paths_across_tools(self):
        registry = build_default_registry(self.root)
        def call(tool, **kwargs):
            return json.loads(registry.execute(tool, kwargs))
        text = "from pathlib import Path\nprint(Path.cwd().name)"
        self.assertTrue(call("write_job_file", rel_path="test/_work/probe.py", content=text)["ok"])
        for prefix in ("", "jobs/", "jobs\\", str(self.root / "jobs") + "/"):
            path = prefix + "test/_work/probe.py"
            out = call("run_job_script", script_path=path, workdir=prefix + "test")
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["stdout"].strip(), "test")
            self.assertIn("Path.cwd", call("read_local_file", file_path=path)["content"])
        self.assertFalse(call("run_job_script", script_path="../outside.py")["ok"])
        self.assertFalse(call("write_job_file", rel_path="../outside.py", content=text)["ok"])
        self.assertFalse(call("run_job_script", script_path="test/_work/probe.py", workdir="../")["ok"])

    def test_page_reader_rejects_archives_and_bounds_unknown_sizes(self):
        from tools.literature_resolver import fetch_url
        with patch("tools.literature_resolver.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.url = "https://example.org/data.tar.gz?format=raw"
            response.headers = {"Content-Type": "application/octet-stream", "Content-Length": "9000000000"}
            result = fetch_url(response.url)
            self.assertEqual(result["access_status"], "binary_file")
            self.assertEqual(result["content_length"], 9000000000)
            self.assertTrue(get.call_args.kwargs["stream"])
            response.iter_content.assert_not_called()
            response.url = "https://example.org/content"
            response.headers = {}
            response.iter_content.return_value = iter([b"PK\x03\x04archive"])
            self.assertEqual(fetch_url(response.url)["access_status"], "binary_file")
            response.encoding = "utf-8"
            response.headers = {"Content-Type": "text/plain"}
            def text_stream():
                for _ in range(129):
                    yield b"word " * 3277
                self.fail("Reader did not stop at the preview limit")
            response.iter_content.return_value = text_stream()
            result = fetch_url(response.url, 500)
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["content"]), 500)

    def test_publisher_workbook_suffix_does_not_determine_format(self):
        from openpyxl import Workbook
        from tools.workbook_preview import workbook_preview, _large_workbook_index
        x = Workbook()
        x.active.append(["sample", "value"])
        x.active.append(["second", 42])
        path = self.work / "data.xls"
        x.save(path)
        result = workbook_preview(path)
        self.assertEqual(result["format"], "xlsx")
        self.assertEqual(result["previews"][0]["sample"][1][:2], ["second", "42"])
        missing = workbook_preview(path, sheet="Sheet 2")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["names"], ["Sheet"])
        self.assertFalse(missing["previews"])
        with zipfile.ZipFile(path) as parts:
            self.assertEqual(_large_workbook_index(parts, "", "Other"), missing)
            info = _large_workbook_index(parts, "", "")
            self.assertTrue(info["index_only"])
            self.assertEqual(info["names"], ["Sheet"])
            self.assertEqual(info["previews"], [])
        archive = self.work / "data.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.write(path, "supplement/data.xls")
        self.assertEqual(workbook_preview(archive, "supplement/data.xls")["format"], "xlsx")
        # Embedded themes can make a BIFF container look like a ZIP.
        path.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + path.read_bytes())
        legacy = Mock()
        book = legacy.open_workbook.return_value
        book.sheet_names.return_value = ["Data"]
        ws = book.sheet_by_name.return_value
        ws.nrows, ws.ncols = 2, 4
        ws.row_values.return_value = ["", 42]
        with patch.dict(sys.modules, {"xlrd": legacy}):
            result = workbook_preview(path, sheet="Data", start_row=2, start_column=3)
        self.assertEqual(result["format"], "xls")
        self.assertEqual(result["previews"][0]["sample"], [[None, "42"]])
        ws.row_values.assert_called_once_with(1, 2, 14)
        book.release_resources.assert_called_once()
        with patch.dict(sys.modules, {"xlrd": legacy}):
            missing = workbook_preview(path, sheet="Unknown")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["names"], ["Data"])
        self.assertEqual(book.release_resources.call_count, 2)

    def test_workbook_preview_reads_selected_cells_inside_job_zip_only(self):
        from openpyxl import Workbook
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        book = Workbook()
        book.active.append(["heading"])
        second = book.create_sheet("Supplement S4")
        second["C7"] = "=1+2"
        second["D7"] = 0
        source = self.work / "sample.xlsx"
        book.save(source)
        archive = self.work / "fixture.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.write(source, "dir/sample.xlsx")
        args = {"file_path": str(archive), "member": "dir/sample.xlsx"}
        output = json.loads(registry.execute("inspect_workbook", args))
        self.assertEqual(output["names"], ["Sheet", "Supplement S4"])
        self.assertFalse((self.work / "dir").exists())
        for payload in (args, {"file_path":str(source)}):
            result = json.loads(registry.execute("inspect_workbook",
                dict(payload, sheet="Supplement S4", start_row=7, start_column=3)))
            self.assertEqual(result["previews"][0]["sample"][0][:2], ["=1+2", "0"])
        registry.active_work = self.root / "jobs/other/_work"
        self.assertIn("error", json.loads(registry.execute("inspect_workbook", args)))

    def test_long_script_output_keeps_final_error_and_summary(self):
        registry = build_default_registry(self.root)
        script = self.work / "failing.py"
        script.write_text("import sys\nprint('a'*5000, 'final marker')\n"
                          "print('warning'*1000, file=sys.stderr)\nraise ValueError('bad option')\n")
        raw = registry.execute("run_job_script", {"script_path": str(script)})
        result = json.loads(raw)
        self.assertFalse(result["ok"])
        self.assertEqual(result["last_frame_line"], 4)
        self.assertEqual(result["failure_kind"], "ValueError")
        self.assertIn("final marker", result["stdout"])
        self.assertIn("ValueError: bad option", result["stderr"])
        self.assertLessEqual(len(result["stderr"]), 4000)
        self.assertNotIn("bad option", raw[:220])

    def test_attachment_list_without_unpacking_or_clobbering(self):
        from contextlib import nullcontext
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as bundle:
            bundle.writestr("nested/", b"")
            bundle.writestr("nested/table.xlsx", "test")
            bundle.writestr("plot.webp", "image")
        registry = build_default_registry(self.root)
        for content, success in [(buf.getvalue(), True), (b"invalid", False)]:
            reply = Mock(status_code=200, url="https://example.org/source", headers={})
            reply.iter_content.return_value = [content]
            with patch("requests.get", return_value=nullcontext(reply)):
                result = json.loads(registry.execute("download_to_job", {
                    "url": reply.url, "rel_path": "test/_work/attachments.zip"}))
            self.assertEqual(result["ok"], success)
            if success:
                self.assertEqual(result["members"], ["nested/table.xlsx", "plot.webp"])
                self.assertEqual(result["workbook_members"], ["nested/table.xlsx"])
                self.assertEqual((result["entry_count"], result["directory_count"], result["member_count"]),
                                 (3, 1, 2))
                self.assertIn("not z.is_dir()", result["inventory_note"])
            self.assertFalse((self.work/"nested").exists())
            self.assertEqual((self.work/"attachments.zip").read_bytes(), buf.getvalue())

    def test_attachment_index_without_excel_does_not_treat_images_as_a_workbook(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        path = self.work / "images.zip"
        with zipfile.ZipFile(path, "w") as z:
            for n in range(90):
                z.writestr(f"img/{n}.JPG", "placeholder")
            z.writestr("data.csv", "a,b\n")
            z.writestr("__MACOSX/._book.xlsx", "metadata")
        args = {"file_path": str(path)}
        out = json.loads(registry.execute("inspect_workbook", args))
        self.assertTrue(out["index_only"])
        self.assertFalse(out["previews"])
        self.assertEqual(out["workbook_count"], 0)
        self.assertEqual(out["file_types"][".jpg"], 90)
        self.assertIn("Skip", out["workbook_hint"])
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("nested/late.XLSX", "never read by index")
        out = json.loads(registry.execute("inspect_workbook", args))
        self.assertEqual(out["workbook_members"], ["nested/late.XLSX"])
        self.assertFalse((self.work / "nested").exists())

    def test_html_download_reports_static_rows_before_extraction(self):
        from contextlib import nullcontext
        registry = build_default_registry(self.root)
        for content, rows in [(b'<figure><img src="tab.png"></figure>', 0),
                              (b"<table><tr><td>A</td></tr></table>", 1)]:
            reply = Mock(status_code=200, url="https://example.org/table",
                         headers={"Content-Type": "text/html"})
            reply.iter_content.return_value = [content]
            with patch("requests.get", return_value=nullcontext(reply)):
                result = json.loads(registry.execute("download_to_job", {
                    "url": reply.url, "rel_path": "test/_work/table.html"}))
            self.assertEqual(result["html_table_rows"], rows)
            self.assertEqual("html_hint" in result, not rows)

    def test_nested_compression_hints_are_bounded_and_do_not_deserialize(self):
        import gzip
        from agent.react_tool_agent import _compression_hint
        raw = b"X\n\x00\x00\x00\x03" + b"\0" * 200000
        data = gzip.compress(gzip.compress(raw))
        result = _compression_hint(data)
        self.assertEqual(result["gzip_layers_detected"], 2)
        self.assertEqual(result["payload_hint"], "R serialization header")
        self.assertIn("Nested gzip", result["read_hint"])
        self.assertEqual(_compression_hint(gzip.compress(b"id,a,b\n")), {"gzip_layers_detected": 1})
        self.assertFalse(_compression_hint(b"plain text"))
        self.assertFalse(_compression_hint(b"\x1f\x8bnot gzip"))

    def test_repeated_slow_search_points_to_prior_catalogue_and_allows_explicit_completion(self):
        from contextlib import nullcontext
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        base = "https://journal.test/index"
        block = b"a" * 1048576
        dest = self.work / "search.html"
        dest.write_text("prior")
        def download(url, name, chunks, elapsed=60, **kwargs):
            response = Mock(status_code=200, url=url, headers={"Content-Type": "text/html"})
            response.iter_content.return_value = chunks
            with patch("requests.get", return_value=nullcontext(response)), patch("agent.react_tool_agent.time") as clock:
                clock.monotonic.side_effect = [0, elapsed]
                return json.loads(registry.execute("download_to_job", {
                    "url": url, "rel_path": f"test/_work/{name}.html", "max_mb": 2, **kwargs}))
        first = download(base, "list", [block, block, b"end"])
        query = base + "?q=example"
        repeated = download(query, "search", [block, b"tail"])
        self.assertEqual(repeated["earlier_partial_text_path"], first["partial_text_path"])
        self.assertNotIn("file_path", repeated)
        self.assertEqual(dest.read_text(), "prior")
        self.assertTrue(download(query, "search", [block, b"tail"], allow_matching_prefix=True)["ok"])
        self.assertTrue(dest.read_bytes().endswith(b"tail"))
        self.assertTrue(download(query, "search", [block, b"tail"], elapsed=2)["ok"])
        self.assertTrue(download(query, "search", [b"other", block])["ok"])
        self.assertTrue(download(base + "?page=2", "search", [block, b"tail"])["ok"])

    def test_partial_catalogue_is_only_searchable_explicitly_and_never_complete(self):
        from contextlib import nullcontext
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        args = {"url": "https://example.org/index", "rel_path": "test/_work/index.html", "max_mb": 1}
        response = Mock(status_code=200, url=args["url"], headers={"Content-Type": "text/html"})
        response.iter_content.return_value = [b"<td>sample id</td>", b"x" * 1048576]
        with patch("requests.get", return_value=nullcontext(response)):
            result = json.loads(registry.execute("download_to_job", args))
        self.assertFalse(result["ok"])
        self.assertFalse(result["resumable"])
        self.assertFalse((self.work / "index.html").exists())
        def search(path, query):
            return json.loads(registry.execute("search_workspace_text", {"rel_dir": str(path), "query": query}))
        self.assertEqual(search(self.work, "sample id")["hit_count"], 0)
        for query, expected in [("sample id", 1), ("missing", 0)]:
            match = search(result["partial_text_path"], query)
            self.assertTrue(match["incomplete_source"])
            self.assertTrue(match["truncated"])
            self.assertEqual(match["hit_count"], expected)

    def test_interrupted_download_is_atomic_and_resumable(self):
        from contextlib import nullcontext
        registry = build_default_registry(self.root)
        dest = self.work / "sample.gz"
        dest.write_bytes(b"prior")
        args = {"url": "https://example.org/data.gz", "rel_path": "test/_work/sample.gz"}
        def download(status, chunks, **headers):
            response = Mock(status_code=status, url=args["url"], headers={"ETag": '"version"', **headers})
            response.iter_content.return_value = chunks
            with patch("requests.get", return_value=nullcontext(response)) as get:
                result = json.loads(registry.execute("download_to_job", args))
            return result, get.call_args.kwargs["headers"]

        def streamed():
            yield b"abc"
            raise TimeoutError()

        result, _ = download(200, streamed(), **{"Content-Length": "6"})
        self.assertFalse(result["ok"])
        self.assertTrue(result["resumable"])
        self.assertTrue(result["retryable"])
        self.assertEqual(dest.read_bytes(), b"prior")
        result, headers = download(206, [b"def"], **{"Content-Range": "bytes 3-5/6"})
        self.assertEqual(headers["Range"], "bytes=3-")
        self.assertEqual(headers["If-Range"], '"version"')
        self.assertEqual(result["sha256"], hashlib.sha256(b"abcdef").hexdigest())
        self.assertEqual(dest.read_bytes(), b"abcdef")
        self.assertFalse(download(200, [b"abc"], **{"Content-Length": "6"})[0]["ok"])
        self.assertFalse(download(206, [b"def"], **{"Content-Range": "bytes 1-3/6"})[0]["ok"])
        self.assertFalse(download(200, [b"html"], **{"Content-Type": "text/html"})[0]["ok"])
        self.assertFalse(download(200, [], **{"Content-Length": "210000000"})[0]["ok"])
        self.assertEqual(dest.read_bytes(), b"abcdef")

        # Matching ETags alone do not make an inconsistent range safe to append.
        download(200, streamed(), **{"Content-Length": "6"})
        bad, _ = download(206, [b"defg"], **{"Content-Range": "bytes 3-6/7"})
        self.assertFalse(bad["resumable"])
        self.assertFalse(bad["retryable"])
        _, headers = download(200, streamed(), **{"Content-Length": "6"})
        self.assertNotIn("Range", headers)
        for chunks, headers in [
            ([b"d", b"ef"], {"Content-Range": "bytes 3-4/6"}),
            ([b"def"], {"Content-Range": "bytes 3-5/6", "Content-Length": "2"}),
        ]:
            bad, _ = download(206, chunks, **headers)
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["partial_bytes"], 3)
            self.assertEqual(dest.read_bytes(), b"abcdef")
        short, _ = download(206, [b"d"], **{"Content-Range": "bytes 3-5/6"})
        self.assertTrue(short["retryable"])
        part, _ = download(206, [b"e"], **{"Content-Range": "bytes 4-4/6"})
        self.assertTrue(part["retryable"])
        resumed, _ = download(206, [b"f"], **{"Content-Range": "bytes 5-5/6"})
        self.assertEqual(resumed["resumed_from"], 5)
        self.assertEqual(dest.read_bytes(), b"abcdef")

    def test_download_sidecars_alone_do_not_establish_a_source(self):
        for suffix in ("part", "validator"):
            (self.work / f".paper.pdf.123.{suffix}").write_text("incomplete")
        issue = stage_issue("stage1_discovery", self.case, {"final_answer": "STATUS: SOURCE_READY"})
        self.assertIn("verified source", issue)

    def test_rate_limit_respects_cooldown_and_stops_on_quota(self):
        from providers.openai_provider import _post_with_rate_limit, APIError
        busy = Mock(status_code=429, headers={"Retry-After": "12"}, text="rate limited")
        success = Mock(status_code=200)
        quota = Mock(status_code=429, text="insufficient_quota")
        with patch("providers.openai_provider.requests.post", side_effect=[busy, success, quota]), \
                patch("providers.openai_provider.time.sleep") as sleep:
            self.assertIs(_post_with_rate_limit("endpoint"), success)
            self.assertGreaterEqual(sleep.call_args.args[0], 12)
            with self.assertRaises(APIError):
                _post_with_rate_limit("endpoint")
            self.assertEqual(sleep.call_count, 1)

    def test_cooldown_dates_and_bounded_pressure(self):
        from providers.openai_provider import _post_with_rate_limit, APIError
        responses = [Mock(status_code=429, text="slow", headers=headers) for headers in (
            {"Retry-After": "Thu, 01 Jan 1970 00:01:40 GMT"}, {"retry-after-ms": "2000"},
            {"Retry-After": "invalid"}, {}, {"Retry-After": "601"})]
        usage = {}
        with patch("providers.openai_provider.time.time", return_value=10), \
                patch("providers.openai_provider.time.sleep") as sleep, \
                patch("providers.openai_provider.requests.post", side_effect=responses) as send:
            result = _post_with_rate_limit("endpoint", usage=usage)
            self.assertEqual(result.status_code, 429)
            self.assertEqual(send.call_count, 4)
            self.assertEqual(usage["rate_limits"], 4)
            self.assertNotIn("usage", send.call_args.kwargs)
            self.assertEqual(sleep.call_count, 3)
            for item, seconds in zip(sleep.call_args_list, [90, 2, 120]):
                self.assertTrue(seconds <= item.args[0] < seconds + 2)
            with self.assertRaises(APIError):
                _post_with_rate_limit("endpoint")
            self.assertEqual(sleep.call_count, 3)

    def test_bounded_context_keeps_tool_pairs(self):
        from agent.react_tool_agent import bounded_context
        history = [{"role": "system", "content": "instruction"},
                   {"role": "assistant", "tool_calls": [{"id": "first"}]},
                   {"role": "tool", "tool_call_id": "first", "content": "x" * 9000},
                   {"role": "user", "content": "next"}]
        sent = bounded_context(history, 3000)
        self.assertEqual(len(sent), len(history))
        self.assertEqual(sent[2]["tool_call_id"], "first")
        self.assertLess(len(sent[2]["content"]), 3000)
        self.assertEqual(len(history[2]["content"]), 9000)

    def test_compaction_preserves_middle_of_review_and_later_defects(self):
        from agent.react_tool_agent import bounded_context
        full = json.dumps({"ok": True, "verdict": "NEEDS_REFINEMENT", "metadata": "x"*3000,
                           "blocking_defects": [{"region": "axis", "fix_instruction": "lighter rule" + "y"*700},
                                                {"region": "legend", "fix_instruction": "restore italics"}],
                           "expected_data_differences": ["counts"], "artifacts": "z"*3000})
        messages = [{"role": "tool", "name": "visual_critique_figures", "content": full, "tool_call_id": "old"},
                    {"role": "assistant", "content": "next"}]
        result = bounded_context(messages, 2000)
        body = result[0]["content"]
        self.assertLess(len(body), 1500)
        for text in ("lighter rule", "restore italics", "Preserve supported data"):
            self.assertIn(text, body)
        self.assertEqual(messages[0]["content"], full)
        self.assertEqual(result[0]["tool_call_id"], "old")

    def test_normalized_tool_copy_does_not_displace_current_review(self):
        from agent.react_tool_agent import bounded_context
        arguments = json.dumps({"content": "x" * 6000})
        raw = [{"type": "function_call", "name": "write_job_file", "call_id": "a", "arguments": arguments}]
        call = {"id": "a", "function": {"name": "write_job_file", "arguments": arguments}}
        review = json.dumps({"ok": True, "verdict": "NEEDS_REFINEMENT", "blocking_defects": [],
                             "metrics": {"equal_width_typography": {"unique_matches": 34, "median_ratio": .9155,
                                         "ratio_range": [.86, 1.03], "examples": ["detailed" * 420]}}})
        history = [{"role": "assistant", "tool_calls": [call], "_responses_output": raw},
                   {"role": "tool", "tool_call_id": "a", "content": "done"},
                   {"role": "assistant", "tool_calls": [{"id": "b"}]},
                   {"role": "tool", "name": "visual_critique_figures", "content": review, "tool_call_id": "b"},
                   {"role": "user", "content": "fix the new findings"}]
        self.assertEqual(bounded_context(history, 12000), history)
        compact = bounded_context(history, 7600)
        self.assertEqual(compact[3]["tool_call_id"], "b")
        self.assertIn("median 0.9155", compact[3]["content"])
        self.assertIn("34 matches", compact[3]["content"])
        self.assertNotIn("detailed", compact[3]["content"])
        self.assertEqual(history[3]["content"], review)
        self.assertEqual(compact[0]["_responses_output"], raw)

    def test_failed_probe_can_be_retried_by_the_planner(self):
        registry = Mock()
        registry.openai_tools.return_value = []
        registry.execute.side_effect = ['{"ok": false, "failure_kind": "timeout"}',
                                        '{"ok": true, "status": {"size": "image_changed"}}']
        provider = Mock()
        provider.chat_with_tools.side_effect = [
            *[{"role": "assistant", "tool_calls": [
                {"id": str(i), "function": {"name": "probe_plot_parameters",
                                             "arguments": '{"changes":{"size":6}}'}}]} for i in range(2)],
            {"role": "assistant", "content": "done"},
        ]
        agent = ReActToolAgent(provider=provider, registry=registry, project_root=self.root)
        agent._case = self.case
        agent._budget = StepBudget(stage="stage2_reconstruction")
        agent.chat_turn("check", verbose=False)
        self.assertEqual(registry.execute.call_count, 2)
        self.assertTrue(json.loads(agent.messages[-2]["content"])["ok"])

    def test_compaction_headroom_preserves_prefix_and_full_history(self):
        agent = ReActToolAgent(provider=Mock(), registry=Mock(), system_prompt="task")
        for i in range(5):
            agent.messages.extend([{"role": "assistant", "tool_calls": [{"id": str(i)}]},
                                   {"role": "tool", "tool_call_id": str(i), "content": "x" * 2600}])
        sent = agent._model_messages(13000)
        self.assertLess(len(sent[2]["content"]), 2600)
        self.assertEqual(len(agent.messages[2]["content"]), 2600)
        agent.messages.append({"role": "user", "content": "a" * 2200})
        self.assertEqual(agent._model_messages(13000)[:-1], sent)
        agent.reset()
        self.assertEqual(agent._model_messages(), [{"role": "system", "content": "task"}])

    def test_discovery_grants_progress_for_new_sources_not_copies_or_metadata(self):
        from agent.react_tool_agent import repair_snapshot
        from agent.step_budget import StepBudget
        budget = StepBudget()
        budget.start_stage("stage1_discovery")
        def snapshot():
            return repair_snapshot(self.case, budget.stage)
        (self.work / "progress.json").write_text("state")
        (self.work / "missing.jpg.part").write_bytes(b"unfinished")
        self.assertFalse(snapshot())
        for suffix in ("jpg", "tar", "html"):
            path = self.work / ("original." + suffix)
            path.write_bytes(suffix.encode() * 40000)
            self.assertGreater(budget.extension(snapshot(), []), 0)
            (self.work / ("copy." + suffix)).write_bytes(path.read_bytes())
            self.assertEqual(budget.extension(snapshot(), []), 0)
            with path.open("r+b") as file:
                file.seek(path.stat().st_size // 2)
                file.write(b"!")
            self.assertGreater(budget.extension(snapshot(), []), 0)

    def test_long_namespaced_caption(self):
        xml = ('<article xmlns="urn:jats"><fig><label>Fig. 8</label><caption>' + "a" * 3600
               + ' (O) final</caption></fig><fig><label>Fig. S8</label><caption>other</caption></fig>'
               + '<sec><title>Extended Data</title><fig><label>Fig. 8</label>'
               + '<caption>extra</caption></fig></sec></article>')
        for target, ending in [("Figure 8O", "(O) final"), ("Fig S8a", "other"),
                               ("Extended Data Fig. 8b", "extra")]:
            hits = _parse_epmc_xml(xml, target)["matched_figures"]
            self.assertEqual(len(hits), 1)
            self.assertTrue(hits[0]["caption"].endswith(ending))

    def test_catalogue_beyond_16mb_and_across_unicode_windows(self):
        registry = build_default_registry(self.root)
        source = self.work / "catalogue.htm"
        with source.open("wb") as f:
            for _ in range(17000):
                f.write(b"A" * 1000 + b"\r\n")
            f.write(("甲" * 262140 + "CrossBoundary" + "乙" * 270000 + "\r\nLast").encode())
        args = {"rel_dir": str(self.work), "query": "CrossBoundary|^Last$"}
        result = json.loads(registry.execute("search_workspace_text", args))
        self.assertFalse(result["truncated"])
        self.assertEqual([(h["line"], h["column"]) for h in result["hits"]], [(17001, 262141), (17002, 1)])
        self.assertIn("CrossBoundary", result["hits"][0]["text"])
        self.assertIn("long_line_note", result)
        self.assertFalse(result["skipped_examples"])

    def test_window_boundaries_do_not_introduce_line_anchors(self):
        import re
        from tools.text_search import text_hits
        line = "x" * 262144 + "x" * 262144
        hits = list(text_hits(io.StringIO(line), re.compile("^x|x$"), {}))
        self.assertEqual([hit["column"] for hit in hits], [1, len(line)])

    def test_xml_hits_and_continuation_on_long_unwrapped_lines(self):
        registry = build_default_registry(self.root)
        source = self.work / "article.nxml"
        line = "<article>" + "甲" * 25000 + "Fig. 7" + "乙" * 24500 + "Fig. 7</article>"
        source.write_text(line + "\nend", encoding="utf-8")
        args = {"rel_dir":str(source), "query": "Fig. 7"}
        matches = json.loads(registry.execute("search_workspace_text", args))
        self.assertEqual(matches["hit_count"], 2)
        self.assertEqual(matches["hits"][0]["column"], line.index("Fig. 7")+1)
        self.assertTrue(all("Fig. 7" in hit["text"] for hit in matches["hits"]))
        args = {"start_line":1, "end_line":1}
        parts = []
        while args:
            result = json.loads(registry.execute("read_local_file", {"file_path":str(source), **args}))
            parts.append(result["content"].split(": ",1)[1])
            args = result["next_read"]
            self.assertLessEqual(len(parts),3)
        self.assertEqual("".join(parts), line)
        result = json.loads(registry.execute("read_local_file", {"file_path":str(source)}))
        self.assertEqual(result["shown_lines"], "1-1")
        self.assertEqual(result["total_lines"], 2)

    def test_large_text_preview_streams_across_unicode_and_crlf_boundaries(self):
        registry = build_default_registry(self.root)
        source = self.work / "long.tsv"
        with source.open("wb") as out:
            out.write(("header\r\n" + "甲"*65536 + "乙"*30000 + "\r\n").encode())
            out.write(b"data\trow\n" * 200000)
        with patch.object(Path, "read_text", side_effect=AssertionError("whole-file read")):
            args = {"file_path": str(source), "start_line": 2, "end_line": 2, "start_column": 65536}
            first = json.loads(registry.execute("read_local_file", args))
            last = json.loads(registry.execute("read_local_file", {"file_path": str(source), **first["next_read"]}))
        self.assertEqual(first["total_lines"], 200002)
        self.assertEqual(first["shown_lines"], "2-2")
        self.assertEqual(first["content"][3:]+last["content"][3:], "甲"+"乙"*30000)
        self.assertIsNone(last["next_read"])

    def test_source_files_are_routed_by_figure_family(self):
        names = ["Source Data Fig. 80", "Source Data Extended Data Fig. 8",
                 "Supplementary Table 1 discussing Fig. 8", "Source data for Figure 8",
                 "Supplementary Figure 8", "Figure S8"]
        xml = '<article xmlns:xlink="http://www.w3.org/1999/xlink">' + "".join(
            f'<supplementary-material><media xlink:href="f{i}.xlsx"><caption>{title}</caption>'
            '</media></supplementary-material>' for i, title in enumerate(names)) + '</article>'
        for target, expected in [("Fig. 8c", [3]), ("Extended Data Fig. 8b", [1]),
                                 ("Fig S8", [4, 5]), ("Fig 1", [])]:
            result = _parse_epmc_xml(xml, target)
            self.assertEqual(result["attachment_count"], 6)
            self.assertEqual([x["href"] for x in result["supplementary_files"] if x["matches_figure"]],
                             [f"f{i}.xlsx" for i in expected])

    def test_intermediate_html_never_counts_as_paper_evidence(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        target = self.work / "paper.html"
        target.write_bytes(b"previous")
        with patch("requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code, response.encoding = 200, "utf-8"
            response.url = "https://journal.test/redirect"
            response.headers = {"Content-Type": "text/html"}
            response.iter_content.return_value = [
                b'<title>Redirecting</title><meta http-equiv="REFRESH" content="2;url=/go">']
            args = {"url": response.url, "figure_id": "Figure 7"}
            result = json.loads(registry.execute("extract_paper_sources", args))
            self.assertFalse(result["ok"])
            self.assertEqual(result["access_status"], "redirect_only")
            self.assertNotIn("saved_html", result)
            self.assertFalse((self.work / "paper").exists())
            result = json.loads(registry.execute("download_to_job", {
                "url": response.url, "rel_path": str(target)}))
            self.assertEqual(result["access_status"], "redirect_only")
            self.assertEqual(target.read_bytes(), b"previous")
            response.iter_content.return_value = [
                b'<title>Link Resolver</title><p>Choose your provider to view the article</p>']
            result = json.loads(registry.execute("extract_paper_sources", args))
            self.assertEqual(result["access_status"], "locator_only")
            self.assertNotIn("saved_html", result)
            response.iter_content.return_value = [
                b"<title>Study</title><article><figure><figcaption>Fig. 7</figcaption></figure></article>"]
            result = json.loads(registry.execute("extract_paper_sources", args))
            self.assertTrue(result.get("saved_html"))
            self.assertEqual(result["figure_count"], 1)

    def test_publisher_metadata_is_not_full_text_and_direct_jats_is_xml(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        with patch("requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code, response.encoding = 200, "utf-8"
            response.url = "https://journal.test/get"
            response.headers = {"Content-Type": "application/xml"}
            args = {"url": response.url, "figure_id": "Figure 7a"}
            response.iter_content.return_value = [
                b'<full-text-retrieval-response xmlns="urn:test"><coredata><title>Study</title>'
                b'</coredata></full-text-retrieval-response>']
            result = json.loads(registry.execute("extract_paper_sources", args))
            self.assertEqual(result["access_status"], "metadata_only")
            self.assertFalse((self.work / "paper").exists())
            response.iter_content.return_value = [
                b'<article><body><fig><label>Figure 7</label></fig></body></article>']
            result = json.loads(registry.execute("extract_paper_sources", args))
            self.assertEqual(result["matched_figures"][0]["label"], "Figure 7")
            self.assertTrue(result["saved_xml"]["file_path"].endswith(".xml"))
            self.assertNotIn("saved_html", result)

    def test_html_fallback_preserves_family_relative_urls_and_provenance(self):
        html = b"""
        <figure><figcaption>Fig. 7: Includes Extended Data Fig. 7.</figcaption>
        <img src="/main.png"></figure>
        <h3><a data-supp-info-image="//images.test/17.jpg" href="figures/17">
        Extended Data Fig. 7 <i>Label</i></a></h3><div>Panel a and panel b</div>
        <figure><h3>Figure S7</h3><img src="extra.jpg"><figcaption>Extra</figcaption></figure>
        <a href="raw/a.xlsx">Source data for Extended Data Fig. 7</a>
        <a href="b.xlsx">Source Data Figure 7</a>
        <a href="c.xlsx">Table about Extended Data Fig. 7</a>
        <a href="javascript:void(0)">Source data</a>
        """
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        with patch("tools.literature_resolver.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code, response.encoding = 200, "utf-8"
            response.url = "https://journal.test/paper/"
            response.headers = {"Content-Type": "text/html"}
            response.iter_content.return_value = [html]
            def extract(label):
                return json.loads(registry.execute("extract_paper_sources", {
                    "url": "https://doi.org/test", "figure_id": label}))
            data = extract("Extended Data Fig. 7a")
            self.assertEqual(data["figure_count"], 3)
            self.assertEqual(data["attachment_count"], 3)
            self.assertEqual([a["href"] for a in data["supplementary_files"] if a["matches_figure"]],
                             ["https://journal.test/paper/raw/a.xlsx"])
            (fig,) = data["matched_figures"]
            self.assertEqual(fig["graphic"], "https://images.test/17.jpg")
            self.assertEqual(fig["page_url"], "https://journal.test/paper/figures/17")
            self.assertIn("Panel a", fig["caption"])
            path = Path(data["saved_html"]["file_path"])
            self.assertEqual(path.read_bytes(), html)
            self.assertTrue(extract("Extended Data Fig. 7a")["reused_in_current_run"])
            self.assertEqual(get.call_count, 1)
            self.assertEqual(extract("Fig 7")["matched_figures"][0]["graphic"], "https://journal.test/main.png")
            self.assertEqual(extract("Fig S7b")["matched_figures"][0]["graphic"], response.url + "extra.jpg")
            self.assertEqual(extract("Fig 70")["matched_figures"], [])
            response.iter_content.return_value = [html, b" " * (2 * 1024 * 1024)]
            self.assertNotIn("saved_html", extract("Fig 99"))

    def test_standalone_image_caption_is_bound_to_its_figure(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        html = """
        <h1>Extended Data Fig. 4: Main title</h1>
        <figure><img alt="Extended Data Fig. 4: Main title" src="//img.test/14.png"
            aria-describedby="details"><div id="details"><p><b>a</b>, One.
            <strong>b–d</strong>, Others. <b>Control</b></p></div></figure>
        <figure><img alt="Figure S4" src="extra.png"><figcaption>Other.
            <b>A</b> sample <b>E</b> detail.</figcaption></figure>
        <figure><figcaption>Fig. 4. <b>a</b> Incomplete legend.</figcaption></figure>
        """
        with patch("tools.literature_resolver.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code, response.encoding = 200, "utf-8"
            response.url = "https://journal.test/paper/figures/14"
            response.headers = {"Content-Type": "text/html"}
            response.iter_content.return_value = [("x" * 1100 + html).encode()]
            def browse(label):
                data = json.loads(registry.execute("fetch_url", {
                    "url": response.url, "figure_id": label, "max_chars": 500}))
                self.assertNotIn("supplementary_files", data)
                self.assertNotIn("Others", data["content"])
                return data["matched_figures"][0]
            fig = browse("Extended Data Fig. 4e")
            self.assertEqual(fig["graphic"], "https://img.test/14.png")
            self.assertEqual(fig["caption_panels"], list("abcd"))
            self.assertIn("unconfirmed", fig["panel_check"])
            self.assertNotIn("panel_check", browse("EDFig4c"))
            self.assertEqual(browse("Figure S4e")["caption_panels"], ["a", "e"])
            self.assertNotIn("panel_check", browse("Figure 4e"))

    def test_jats_panel_evidence_is_advisory_and_family_specific(self):
        xml = """<article><body><fig><label>Fig. 8</label><caption><p>
        <bold>(A)</bold> Left <bold>B</bold> Right.</p></caption></fig>
        <fig><label>Fig. 8D</label><caption>Separate panel</caption></fig>
        <fig><label>Fig. S8</label><caption><bold>C</bold> Extra</caption></fig></body></article>"""
        (fig,) = _parse_epmc_xml(xml, "Figure 8C")["matched_figures"]
        self.assertEqual(fig["caption_panels"], ["a", "b"])
        self.assertIn("panel_check", fig)
        self.assertNotIn("panel_check", _parse_epmc_xml(xml, "Figure 8B")["matched_figures"][0])
        self.assertNotIn("panel_check", _parse_epmc_xml(xml, "Figure S8C")["matched_figures"][0])

    def test_clones_stay_in_active_job_and_check_origin(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        repo = self.work / "repo"
        (repo / ".git").mkdir(parents=True)
        origin = "https://github.com/test/first"
        def clone(job, url=origin):
            return json.loads(registry.execute("clone_github_repo", {"job_id": job, "repo_url": url}))
        with patch("agent.react_tool_agent.subprocess.run") as run:
            run.side_effect = lambda cmd, **kw: Mock(returncode=0, stdout=(
                origin + ".git" if "config" in cmd else "abc123"))
            for job in ("test", "test/_work", "jobs/test/_work", str(self.work)):
                result = clone(job)
                self.assertTrue(result["reused_existing"])
                self.assertEqual(Path(result["local_path"]), repo)
            with patch("agent.react_tool_agent.checkout", side_effect=lambda url, path, **kw:
                       {"reused_existing": False, "local_path": str(path)}):
                other = clone("test", "https://github.com/test/other")
            self.assertFalse(other["reused_existing"])
            self.assertNotEqual(Path(other["local_path"]), repo)
            self.assertEqual(Path(other["local_path"]).parent, self.work)
            self.assertFalse(clone("jobs/wrong")["clone_success"])
            self.assertFalse((self.root / "jobs/test__work").exists())
            self.assertFalse(json.loads(registry.execute("download_to_job", {
                "url": "https://example.org/data", "rel_path": "jobs/wrong/data"}))["ok"])

    def test_stage_file_and_execution_targets_are_case_local(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        other = self.root / "jobs/other"
        other.mkdir()
        probe = other / "probe.py"
        probe.write_text("print(1)")
        here = self.work / "probe.py"
        here.write_text("print(1)")
        for tool, args in [
                ("write_job_file", {"rel_path": str(probe), "content": "changed"}),
                ("run_job_script", {"script_path": str(probe)}),
                ("run_job_script", {"script_path": str(here), "workdir": str(other)})]:
            self.assertFalse(json.loads(registry.execute(tool, args))["ok"])
        self.assertEqual(probe.read_text(), "print(1)")

    def test_script_errors_identify_missing_runtime_dependencies(self):
        registry = build_default_registry(self.root)
        script = self.work / "probe.R"
        script.touch()
        with patch("agent.react_tool_agent._find_rscript", return_value="Rscript"), \
             patch("agent.react_tool_agent._find_pandoc_dir", return_value=None), \
             patch("agent.react_tool_agent.run_script") as run:
            for lang, message, dep in [
                    ("r", "Error in library(pkg) : there is no package called ‘test.pkg’", "test.pkg"),
                    ("python", "ModuleNotFoundError: No module named 'test_pkg'", "test_pkg"),
                    ("r", "cannot open file 'input.csv': No such file or directory", None)]:
                run.return_value = Mock(returncode=1, stderr=message, stdout="")
                result = json.loads(registry.execute("run_job_script", {"script_path": str(script), "language": lang}))
                self.assertEqual(result["failure_kind"], "missing_dependency" if dep else "missing_input")
                self.assertEqual(result.get("missing_dependency"), dep)

    def test_url_status_does_not_infer_paywalls_from_failed_links(self):
        from tools.literature_resolver import fetch_url
        url = "https://example.org/articles/"
        for code, status in [(401, "authentication_required"), (403, "access_denied"),
                             (404, "not_found"), (410, "gone"), (429, "rate_limited"),
                             (503, "server_error"), (400, "http_error")]:
            response = Mock(status_code=code, url=url, headers={})
            response.iter_content.return_value = iter([b"Unavailable"])
            with patch("tools.literature_resolver.requests.get") as get:
                get.return_value.__enter__.return_value = response
                result = fetch_url(url)
            self.assertFalse(result["ok"])
            self.assertEqual(result["access_status"], status)
            self.assertEqual(result["http_status"], code)

    def test_open_access_indexes_distinguish_failed_searches_from_zero_hits(self):
        import requests
        from tools.literature_resolver import search_preprint_and_oa
        def response(data):
            obj = Mock(status_code=200)
            obj.json.return_value = data
            return obj
        with patch("tools.literature_resolver._http_get", side_effect=[
            Mock(status_code=429), response({"resultList": {"result": []}}),
            response({"error": "service down"}), requests.Timeout("private detail")
        ]) as fetch:
            result = search_preprint_and_oa("Study title", "10.1234/example")
        self.assertEqual(fetch.call_count, 4)
        checks = result["source_checks"]
        self.assertEqual(checks["openalex"], dict(status="http_error", http_status=429))
        self.assertEqual(checks["europepmc"]["status"], "no_matches")
        self.assertEqual(checks["zenodo"]["status"], "invalid_response")
        self.assertEqual(checks["crossref"]["status"], "request_error")
        self.assertNotIn("private detail", str(result))
        with patch("tools.literature_resolver._http_get", side_effect=[
            response({"results": [{"id": "W1", "title": "Paper"}]}),
            response({"resultList": {"result": [{"title": "Draft", "bookOrReportDetails": None}]}}),
            response({"hits": {"hits": [{"id": 9, "metadata": {"title": "Data"}}]}})
        ]) as fetch:
            result = search_preprint_and_oa("Study title")
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(result["source_checks"]["crossref"]["status"], "not_queried")
        self.assertEqual(result["openalex"]["id"], "W1")
        self.assertEqual(result["preprints"][0]["title"], "Draft")
        self.assertEqual(result["zenodo_records"][0]["title"], "Data")

    def test_fulltext_is_preserved_in_current_case_only(self):
        xml = "<article><fig><label>Fig. 8</label></fig></article>"
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        with patch("tools.literature_resolver._http_get",
                   return_value=Mock(status_code=200, text=xml, content=xml.encode())) as fetch:
            response = json.loads(registry.execute("extract_paper_sources", {"pmcid": "PMC123"}))
            self.assertEqual(fetch.call_count, 1)
            saved = response["saved_xml"]
            path = Path(saved["file_path"])
            self.assertEqual(path.parent, self.work / "paper")
            self.assertEqual(path.read_bytes(), xml.encode())
            self.assertEqual(saved["sha256"], hashlib.sha256(xml.encode()).hexdigest())
            repeat = json.loads(registry.execute("extract_paper_sources", {"pmcid": "PMC123"}))
            self.assertTrue(repeat["reused_in_current_run"])
            self.assertEqual(fetch.call_count, 1)
            path.write_text("changed")
            registry.execute("extract_paper_sources", {"pmcid": "PMC123"})
            self.assertEqual(fetch.call_count, 2)
            registry.execute("extract_paper_sources", {"pmcid": "PMC123", "figure_id": "Figure 5b"})
            self.assertEqual(fetch.call_count, 3)
            registry.active_work = None
            response = json.loads(registry.execute("extract_paper_sources", {"pmcid": "PMC123"}))
            self.assertNotIn("saved_xml", response)
            self.assertEqual(fetch.call_count, 4)

    def test_staged_panel_can_precede_scaffolding_without_relocation_or_overwrite(self):
        for language in ("Python", "R"):
            destination = self.root / language
            ref = destination / "figure_ref/original_figure.png"
            ref.parent.mkdir(parents=True)
            Image.new("RGB", (8, 12), "#ef8032").save(ref)
            original = ref.read_bytes()
            identity = ref.stat().st_ino
            cmd = [sys.executable, "-X", "utf8", "-B", str(SCRIPTS/"new_case.py"),
                   str(destination), "--paper", "title", "--doi", "doi", "--panel", "ref",
                   "--plot-family", "example", "--language", language]

            def initialize(*extra):
                return subprocess.run([*cmd, *extra], capture_output=True, text=True, encoding="utf8")

            self.assertNotEqual(initialize().returncode, 0)
            with self.subTest(language=language):
                other = destination / "do_not_replace.txt"
                other.write_text("keep")
                self.assertNotEqual(initialize("--preserve-reference").returncode, 0)
                self.assertEqual(other.read_text(), "keep")
                other.unlink()
                ref.write_text("not a PNG")
                self.assertNotEqual(initialize("--preserve-reference").returncode, 0)
                ref.write_bytes(original)
                first = initialize("--preserve-reference")
                self.assertEqual(first.returncode, 0, first.stderr[:450])
                self.assertIn("Preserved", first.stdout)
                self.assertEqual(ref.read_bytes(), original)
                self.assertEqual(ref.stat().st_ino, identity)
                self.assertEqual(list(ref.parent.iterdir()), [ref])
                self.assertTrue((destination / "backend_contract.json").is_file())
                self.assertNotEqual(initialize("--preserve-reference").returncode, 0)
                self.assertEqual(ref.read_bytes(), original)

    def test_scaffold_install_rolls_back_new_entries_on_conflict(self):
        import runpy
        module = runpy.run_path(str(SCRIPTS/"new_case.py"))
        folder = self.package / "figure_ref"
        folder.mkdir(parents=True)
        ref = folder / "original_figure.png"
        Image.new("RGB", (8, 8)).save(ref)
        staged = self.root / "staged"
        (staged / "figure_ref").mkdir(parents=True)
        (staged / "a").mkdir()
        (staged / "a/data").write_text("first file")
        (staged / "b").write_text("second file")
        real_open = Path.open

        def sometimes_fail(path, *args, **kwargs):
            if path == self.package / "b":
                raise OSError("write unavailable")
            return real_open(path, *args, **kwargs)

        with patch.object(Path, "open", sometimes_fail), self.assertRaisesRegex(OSError, "write unavailable"):
            module["_install_beside_reference"](staged, self.package)
        self.assertEqual(list(self.package.iterdir()), [folder])
        self.assertTrue(ref.is_file())

    def test_scaffold_from_zip(self):
        reference = self.root / "reference.zip"
        def scaffold(lang):
            return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / "new_case.py"),
                                   str(self.root / lang), "--paper", "demo", "--doi", "id",
                                   "--plot-family", "sample", "--panel", "8b", "--language", lang,
                                   "--delivery-profile", "compact", "--reference-package", str(reference)],
                                  capture_output=True, text=True, encoding="utf8")
        with zipfile.ZipFile(reference, "w") as z:
            z.writestr("ref/main.R", "stop('do not transfer')")
        self.assertNotEqual(scaffold("R").returncode, 0)
        self.assertFalse((self.root / "R").exists())
        with zipfile.ZipFile(reference, "a") as z:
            z.writestr("ref/report_style.css", "/* css */")
            for locale in ("en", "cn"):
                z.writestr(f"ref/demo_{locale}.Rmd", '---\ntitle: old-title\n---\n# main.R\n~~~r\n# comment\n~~~\n')
        for lang, ext in (("R", "Rmd"), ("Python", "ipynb")):
            result = scaffold(lang)
            self.assertEqual(result.returncode, 0, result.stderr)
            folder = self.root / lang
            self.assertEqual((folder / "report_style.css").read_text(), "/* css */")
            readme = (folder / "README.md").read_text("utf8")
            runner, suffix = ("Rscript", "R") if lang == "R" else ("python", "py")
            self.assertIn(f"`{runner} main.{suffix}`", readme)
            self.assertIn(f"`{runner} plot.{suffix} --config settings.json`", readme)
            self.assertNotRegex(readme, r"scaffold|placeholder|maintainer|__CASE_")
            doc = (folder / f"sample_cn.{ext}").read_text("utf8")
            self.assertIn("main.R 参数区" if lang == "R" else "main.py 参数区", doc)
            self.assertNotIn("old-title", doc)
            self.assertNotIn("# comment", doc)

    def test_section_checks_are_derived_from_reference_not_heading_text(self):
        import importlib.util
        from bs4 import BeautifulSoup
        spec = importlib.util.spec_from_file_location("audit_script", SCRIPTS / "audit_gsea_report.py")
        audit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(audit)
        def sections(title, body):
            return (f'<div class="section level1"><h1>Summary</h1></div><div class="section level1">'
                    f'<div class="section level2"><h2>{title}</h2>{body}</div></div>')
        ref = self.work / "example.zip"
        with zipfile.ZipFile(ref, "w") as z:
            z.writestr("demo/report_style.css", "")
            for lang in ("cn", "en"):
                z.writestr(f"demo/example_{lang}.html", sections("Old input", "<p>Source</p>"))
        expected = audit.reference_subsections(ref)
        self.assertEqual(expected, {"cn":[2], "en":[2]})
        doc = BeautifulSoup(sections("New input", "<p>Result</p>"), "html.parser")
        chapters = doc.select(".level1")
        audit.check_subsections(chapters, expected["cn"], "cn")
        with self.assertRaisesRegex(ValueError, "extra in chapters"):
            audit.check_subsections(chapters, [], "cn")
        audit.check_subsections(chapters, None, "cn")
        doc.p.decompose()
        with self.assertRaisesRegex(ValueError, "empty"):
            audit.check_subsections(chapters, expected["cn"], "cn")
        doc.select_one(".level2").decompose()
        with self.assertRaisesRegex(ValueError, "Missing"):
            audit.check_subsections(chapters, expected["cn"], "cn")

    def test_notebook_rich_parameter_groups_are_numbered_and_linked(self):
        from bs4 import BeautifulSoup
        from tools.notebook_report_renderer import render_ipynb_to_omicsforge_html
        cells = [{"cell_type": "markdown", "source": [f"# Chapter {n}"]} for n in range(1, 9)]
        def rich(body):
            return {"output_type": "display_data", "data": {"text/html": [body]}}
        cells.insert(6, {"cell_type":"code", "source":["print(123)"], "outputs":[
            rich(f'<h2>{name}</h2><pre data-parameter-rows="[]"><code>value</code></pre>')
            for name in ("Input &amp; paths", "样式", "样式")]})
        cells.append({"cell_type":"code","outputs":[rich("<h2>Preview</h2>")]})
        nb = self.work / "demo_cn.ipynb"
        nb.write_text(json.dumps({"cells":cells}), encoding="utf8")
        page = nb.with_suffix(".html")
        render_ipynb_to_omicsforge_html(nb, page, SCRIPTS.parent, execute=False)
        doc = BeautifulSoup(page.read_bytes(), "html.parser")
        sections = doc.select(".section.level2")
        self.assertEqual([s.h2.get_text() for s in sections], ["6.1 Input & paths", "6.2 样式", "6.3 样式"])
        targets = [a["data-unique"] for a in doc.select(".tocify-subheader [data-unique]")]
        self.assertEqual(targets, [s["id"] for s in sections])
        self.assertEqual(len(set(targets)), 3)
        self.assertEqual(len(doc.select("pre[data-parameter-rows]")), 3)
        self.assertEqual(len(doc.select("pre.python")), 1)
        self.assertEqual(doc.select_one(".nb-html-output h2").get_text(), "Preview")

    def test_compact_manual_defaults_in_both_languages(self):
        import re
        for lang, ext in (("R", "Rmd"), ("Python", "ipynb")):
            dest = self.root / lang
            subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / "new_case.py"),
                            str(dest), "--paper", "demo", "--doi", "id", "--plot-family", "sample",
                            "--panel", "8b", "--language", lang, "--delivery-profile", "compact"],
                           check=True, capture_output=True)
            for locale in ("cn", "en"):
                raw = (dest / f"sample_{locale}.{ext}").read_text("utf8")
                if ext == "Rmd":
                    from tools.notebook_report_renderer import ensure_rmd_has_omicsforge_theme
                    self.assertIn("data-parameter-rows", raw)
                    self.assertIn("plotxy-preview-layout", raw)
                    self.assertFalse(ensure_rmd_has_omicsforge_theme(dest / f"sample_{locale}.{ext}", SCRIPTS.parent))
                if ext == "ipynb":
                    raw = "\n".join("".join(c["source"]) for c in json.loads(raw)["cells"]
                                    if c["cell_type"] == "markdown")
                chapters = re.split(r"(?m)^# ", raw)[1:]
                self.assertEqual(len(chapters), 14)
                self.assertNotRegex(raw, r"(?m)^(?:author|subtitle):")
                self.assertEqual(chapters[0].count('class="summary-card"'), 4)
                self.assertLess(chapters[7].index("preview.png"), chapters[7].index("original_figure.png"))
                self.assertIn("| --- | --- |", chapters[12])
                self.assertIn("backend_contract.json", chapters[12])
                self.assertNotIn("__CASE_", chapters[13])
                if ext == "ipynb":
                    cell = json.loads((dest / f"sample_{locale}.{ext}").read_bytes())["cells"][-1]
                    self.assertIn("hide-input", cell["metadata"]["tags"])
                    self.assertIn("show_checks()", "".join(cell["source"]))
                else:
                    self.assertIn("echo=FALSE", chapters[13])
                    self.assertIn("stopifnot", chapters[13])

    def test_manual_parameter_headings_are_localized_without_renaming_controls(self):
        import runpy
        import shutil
        from bs4 import BeautifulSoup
        template = runpy.run_path(str(SCRIPTS / "new_case.py"))
        spec = {"parameters": [{"group": "item_labels", "name": "label_width", "default": 3,
                                "meaning_cn": "标签宽度", "meaning": "Label width"}],
                "parameter_group_titles": {"cn": {"item_labels": "成员名称与样式"},
                                           "en": {"item_labels": "Labels & Style"}}}
        (self.root / "backend_contract.json").write_text(json.dumps(spec), encoding="utf8")
        for locale, field in (("cn", "meaning_cn"), ("en", "meaning")):
            py = template["PY_PARAMETERS"].replace("from IPython.display import HTML, display",
                                                  "HTML = str\ndisplay = print")
            commands = [([sys.executable, "-X", "utf8"], "rows.py", py)]
            if rscript := shutil.which("Rscript"):
                commands.append(([rscript, "--vanilla"], "rows.R", "p <- identity\n" + template["R_PARAMETERS"]))
            for command, name, code in commands:
                script = code.replace("__MEANING__", field).replace("__LOCALE__", locale)
                (self.root / name).write_text(script, encoding="utf8")
                output = subprocess.check_output([*command, name], cwd=self.root).decode("utf8")
                doc = BeautifulSoup(output, "html.parser")
                heading = doc.h2.get_text(strip=True) if name.endswith(".py") else doc.get_text().split("## ")[1].splitlines()[0]
                self.assertEqual(heading, spec["parameter_group_titles"][locale]["item_labels"])
                self.assertEqual(json.loads(doc.pre["data-parameter-rows"]),
                                 [["label_width", "3", spec["parameters"][0][field]]])

    def test_parameter_table_retains_controls_only_in_structured_rows(self):
        import runpy
        import shutil
        from bs4 import BeautifulSoup
        template = runpy.run_path(str(SCRIPTS / "new_case.py"))
        value = "A & B\nC\tD\rE"
        spec = {"parameters": [{"group": "G", "name": "caption", "default": value, "meaning": "Title"}]}
        (self.root / "backend_contract.json").write_text(json.dumps(spec), encoding="utf8")
        py = template["PY_PARAMETERS"].replace("from IPython.display import HTML, display",
                                             "HTML = str\ndisplay = print")
        commands = [([sys.executable], "rows.py", py)]
        rscript = shutil.which("Rscript")
        if rscript:
            commands.append(([rscript, "--vanilla"], "rows.R", "p <- identity\n" + template["R_PARAMETERS"]))
        for command, name, script in commands:
            (self.root / name).write_text(script.replace("__MEANING__", "meaning"), encoding="utf8")
            output = subprocess.check_output([*command, name], cwd=self.root)
            pre = BeautifulSoup(output, "html.parser").pre
            self.assertEqual(json.loads(pre["data-parameter-rows"]), [["caption", value, "Title"]])
            self.assertEqual(pre.code.get_text(), "caption\t" + r"A & B\nC\tD\rE" + "\tTitle")

    def test_html_literals_only_allowed_in_highlighted_source(self):
        from tools.notebook_report_renderer import inspect_rendered_html_health
        page = self.root / "example.html"
        source = ('<pre class="sourceCode python"><code class="sourceCode language-python">'
                  'display(HTML("&lt;table&gt;"))</code></pre>')
        page.write_text(source)
        self.assertEqual(inspect_rendered_html_health(page)["leaked_html_pre_blocks"], 0)
        page.write_text(source + '<pre><code>&lt;table&gt;</code></pre>')
        self.assertEqual(inspect_rendered_html_health(page)["leaked_html_pre_blocks"], 1)

    def test_unicode_checks_ignore_bundled_scripts(self):
        from tools.notebook_report_renderer import inspect_rendered_html_health, analysis_environment
        page = self.root / "test.html"
        content = ('<style id="omicsforge-report-reading-theme">.figure-preview-header{}'
                   '.figure-preview-image{}</style><script>const replacement="\ufffd"</script>')
        page.write_text(content + "<p>字体</p>", "utf8")
        self.assertTrue(inspect_rendered_html_health(page)["ok"])
        page.write_text(content + "<p>&lt;U+5B57&gt;</p>", "utf8")
        self.assertFalse(inspect_rendered_html_health(page)["ok"])
        with patch("tools.notebook_report_renderer.os.name", "nt"):
            self.assertEqual(analysis_environment(r=True)["LC_ALL"], ".UTF-8")

    def test_manual_theme_safe_to_apply_twice(self):
        from tools.notebook_report_renderer import ensure_rmd_has_omicsforge_theme, sync_package_report_style_css
        path = self.root / "sample_cn.Rmd"
        path.write_text("# 图形\n\n" + "\x60\x60\x60{=html}\n<style id='omicsforge-report-reading-theme'>x</style>\n\x60\x60\x60\n\n# 保留尾章\n", "utf8")
        css = self.root / "report_style.css"
        css.write_text("/* local rules */", "utf8")
        self.assertFalse(sync_package_report_style_css(self.root, SCRIPTS.parent))
        self.assertTrue(ensure_rmd_has_omicsforge_theme(path, SCRIPTS.parent))
        self.assertFalse(ensure_rmd_has_omicsforge_theme(path, SCRIPTS.parent))
        raw = path.read_text("utf8")
        self.assertIn("# 保留尾章", raw)
        self.assertIn("data-parameter-rows", raw)
        self.assertEqual(raw.count("\x60\x60\x60"), 6)
        self.assertEqual(raw.count('id="plotxy-preview-layout"'), 1)

    def test_vector_preview_is_bound_to_current_pdf(self):
        import base64
        import pymupdf
        from agent.react_tool_agent import report_preview_issue
        pdf = self.package / "example_output/preview.pdf"
        ref = self.package / "figure_ref/original_figure.png"
        pdf.parent.mkdir(parents=True)
        ref.parent.mkdir(parents=True)
        ref.write_bytes(b"reference")
        def generate(label):
            with pymupdf.open() as doc:
                page = doc.new_page()
                page.insert_text((50, 50), label)
                pdf.write_bytes(doc.tobytes())
            with pymupdf.open(pdf) as doc:
                return base64.b64encode(doc[0].get_svg_image(text_as_path=True).encode()).decode()
        svg = generate("current")
        img = base64.b64encode(ref.read_bytes()).decode()
        report = self.package / "example_cn.html"
        report.write_text("<h1>chapter</h1>" * 8 + f'<img src="data:image/svg+xml;base64,{svg}">'
                          f'<img src="data:image/png;base64,{img}">' + "<h1>chapter</h1>" * 6)
        self.assertFalse(report_preview_issue(report))
        generate("replacement")
        self.assertIn("preview.pdf", report_preview_issue(report))

    def test_truncated_tool_arguments_cannot_write(self):
        provider = Mock()
        provider.chat_with_tools.side_effect = [
            {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": "broken",
             "function": {"name": "write_job_file", "arguments": '{"content":"unfinished'}}]},
            {"role": "assistant", "content": "done"},
        ]
        registry = build_default_registry(self.root)
        with patch.object(registry, "execute", wraps=registry.execute) as run:
            agent = ReActToolAgent(project_root=self.root, provider=provider, registry=registry)
            agent.chat_turn("test", verbose=False)
            run.assert_not_called()
            self.assertIn("append=true", agent.messages[-2]["content"])
        args = {"rel_path": "test/_work/long.txt", "content": "甲\n"}
        self.assertFalse(json.loads(registry.execute("write_job_file", dict(args, append=True)))["ok"])
        registry.execute("write_job_file", args)
        registry.execute("write_job_file", dict(args, content="乙", append=True))
        self.assertEqual((self.work / "long.txt").read_text("utf8"), "甲\n乙")

    def test_continuation_cannot_silently_drop_existing_python_setup(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        path = self.work / "prepare.py"
        before = "from pathlib import Path\nbase = Path('input')\ndef read(p): return str(p)\n"
        fragment = "\nvalue = read(base / 'observations')\nprint(value)\n"
        def write(text, **extra):
            return json.loads(registry.execute("write_job_file", {
                "rel_path": "test/_work/prepare.py", "content": text, **extra}))
        self.assertTrue(write(before)["ok"])
        denied = write(fragment)
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["missing_bindings"], ["base", "read"])
        self.assertEqual(path.read_text("utf8"), before)
        self.assertTrue(write(fragment, append=True)["ok"])
        self.assertEqual(path.read_text("utf8"), before + fragment)
        self.assertTrue(write(fragment, append=False)["ok"])
        self.assertEqual(path.read_text("utf8"), fragment)
        self.assertTrue(write(before + fragment)["ok"])
        self.assertTrue(write("print('base and read are strings')\n")["ok"])
        self.assertFalse(write(fragment, append=None)["ok"])

    def test_pdf_layout_mode_reads_one_page_without_indexing_images(self):
        import pymupdf
        pdf = self.work / "paper.pdf"
        with pymupdf.open() as doc:
            doc.new_page()
            page = doc.new_page(width=400, height=800)
            for i in range(76):
                page.insert_text((20, 20 + i * 10), f"row {i}", fontsize=7, color=(1, 0, 0))
            page.set_rotation(90)
            pdf.write_bytes(doc.tobytes())
        registry = build_default_registry(self.root)
        args = {"file_path": str(pdf), "layout_page": 2}
        first = json.loads(registry.execute("read_local_pdf", args))
        self.assertEqual(first["match_count"], 76)
        self.assertEqual(first["rotation"], 90)
        self.assertEqual(first["unrotated_size_pt"], [400, 800])
        second = json.loads(registry.execute("read_local_pdf", dict(args, layout_offset=first["next_offset"])))
        self.assertEqual(len(first["labels"]) + len(second["labels"]), 76)
        filtered = json.loads(registry.execute("read_local_pdf", dict(args, search_query="ROW 75")))
        self.assertEqual(filtered["labels"][0][6:8], [7, "#ff0000"])
        self.assertEqual(filtered["match_count"], 1)
        region = dict(args, search_query="ROW 75 | row 3", layout_clip=[23, 740, 80, 790])
        clipped = json.loads(registry.execute("read_local_pdf", region))
        self.assertEqual(clipped["match_count"], 1)
        self.assertEqual(clipped["labels"][0][0], "row 75")
        self.assertEqual(clipped["labels"][0][-2:], [20, 770])
        self.assertIn("error", json.loads(registry.execute("read_local_pdf", dict(args, layout_clip=[0, 0, 600, 1]))))

    def test_figure_scope_is_preserved_for_review_and_resume_but_is_job_local(self):
        scope = "Keep the lower plots and omit the decorative heading."
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        prompts = []
        (self.work / "inputs.tsv").write_text("data")

        def run(prompt, verbose):
            prompts.append(prompt)
            if agent._budget.stage == "stage1_discovery":
                return {"status": "completed", "steps_used": 1, "final_answer": "STATUS: SOURCE_READY"}
            agent.registry.execute("visual_critique_figures", {
                "generated_image": str(self.package / "example_output/preview.png"),
                "reference_image": str(self.package / "figure_ref/original_figure.png"),
                "output_dir": str(self.work / "visual_audit"), "figure_context": "Planner notes"})
            return {"status": "completed", "steps_used": 1, "final_answer": "STATUS: BLOCKED"}

        agent.chat_turn = run
        with patch("agent.react_tool_agent.critique_figure_pair", return_value={"ok": False}) as check:
            result = agent.run_staged_reproduction("paper", "Fig. 7", "test", verbose=False, figure_scope=scope)
            self.assertEqual(result["figure_scope"], scope)
            self.assertEqual(agent.registry.figure_scope, "")
            self.assertEqual(agent.registry.figure_id, "")
            agent.run_staged_reproduction("paper", "Fig. 7", "test", verbose=False, resume=True)
            self.assertEqual(check.call_count, 2)
            for call in check.call_args_list:
                self.assertIn(scope, call.kwargs["figure_context"])
                self.assertIn("Target: Fig. 7", call.kwargs["figure_context"])
                self.assertIn("SOURCE_READY", call.kwargs["figure_context"])
                self.assertNotIn("Planner notes", call.kwargs["figure_context"])
        self.assertTrue(all(scope in prompt for prompt in prompts))
        with self.assertRaisesRegex(ValueError, "scope differs"):
            agent.run_staged_reproduction("paper", "Fig. 7", "test", resume=True, figure_scope="other")

    def test_pdf_search_cache_invalidates_on_replace(self):
        import pymupdf
        pdf = self.work / "paper.pdf"
        registry = build_default_registry(self.root)
        def search():
            args = {"file_path": str(pdf), "search_query": "new label"}
            return json.loads(registry.execute("read_local_pdf", args))["hit_count"]
        for value, expected in (("old", 0), ("new\nlabel", 1)):
            with pymupdf.open() as doc:
                doc.new_page().insert_text((40, 40), value)
                pdf.write_bytes(doc.tobytes())
            self.assertEqual(search(), expected)
            self.assertEqual(search(), expected)

    def test_pdf_panel_lookup_includes_neighboring_artwork_and_respects_series(self):
        import pymupdf
        pdf = self.work / "captions.pdf"
        with pymupdf.open() as doc:
            for text in ("Figure 8. Main text (C) overview", "Extended Data Fig. 8 (C) overview",
                         "artwork", "Fig. S8. Detailed results\n(C) Observed distribution"):
                doc.new_page().insert_text((40, 40), text)
            pdf.write_bytes(doc.tobytes())
        registry = build_default_registry(self.root)
        result = json.loads(registry.execute("read_local_pdf", {
            "file_path": str(pdf), "search_query": "Figure S8C"}))
        self.assertEqual(result["hit_count"], 0)
        candidate, = result["figure_page_candidates"]
        self.assertEqual(candidate["inspect_pages"], [3, 4])
        self.assertEqual(candidate["panel_marker"], "(C)")

    def test_explicit_run_log_search_does_not_include_unrelated_jobs(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        (self.work / "replay_cli.log").write_text("wrote PNG and PDF", encoding="utf-8")
        args = {"rel_dir": str(self.work), "query": "wrote PNG", "file_glob": "replay_*.log"}
        result = json.loads(registry.execute("search_workspace_text", args))
        self.assertEqual(result["hit_count"], 1)
        self.assertFalse(json.loads(registry.execute("search_workspace_text", {**args, "file_glob": "*"}))["hits"])
        self.assertFalse(json.loads(registry.execute("search_workspace_text", {**args, "rel_dir": str(self.root)}))["hits"])

    def test_manual_image_order_and_freshness(self):
        from tools.notebook_report_renderer import _inline_local_images
        sources = ["example_output/preview.png", "figure_ref/original_figure.png"]
        for src in sources:
            image = self.package / src
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(src.encode())
        def render(order):
            imgs = "".join(f"<img src='{x}'>" for x in order)
            html = '<h1 class="title">heading</h1>' + "<h1>section</h1>" * 8 + imgs + "<h1>section</h1>" * 6
            for lang in ("cn", "en"):
                (self.package / f"demo_{lang}.html").write_text(_inline_local_images(html, self.package))
        render(reversed(sources))
        self.assertTrue(stage_issue("stage3_manuals", self.case, {}))
        render(sources)
        self.assertFalse(stage_issue("stage3_manuals", self.case, {}))
        (self.package / sources[0]).write_bytes(b"updated")
        self.assertTrue(stage_issue("stage3_manuals", self.case, {}))

    def test_stage_gates_and_restore(self):
        for status, answer, expected, count in [
            ("completed", "**STATUS: BLOCKED**", "BLOCKED", 1),
            ("completed", "done", "INCOMPLETE", 2),
            ("max_steps_reached", "done", "MAX_STEPS_REACHED", 2),
        ]:
            agent = ReActToolAgent(project_root=self.root, provider=Mock(), max_steps=73)
            agent.chat_turn = Mock(return_value={"status": status, "final_answer": answer, "steps_used": 1})
            report = agent.run_staged_reproduction("paper", "Fig5", "test", verbose=False)
            self.assertEqual(agent.chat_turn.call_count, count)
            self.assertEqual(report["overall_status"], expected)
            self.assertEqual(agent.max_steps, 73)
            self.assertTrue(Path(report["handoff_file"]).is_file())
        result = {"final_answer": "**STATUS: SOURCE_READY**"}
        self.assertTrue(stage_issue("stage1_discovery", self.case, result))
        (self.work / "data.tsv").write_text("x\n1")
        self.assertFalse(stage_issue("stage1_discovery", self.case, result))

    def test_resume_routes_an_intact_blocked_render_to_a_fix_before_redrawing(self):
        from agent.react_tool_agent import repair_context

        files = {}
        for rel in ("example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"):
            path = self.package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"current")
            files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        receipt = self.work / "visual_audit/round_1/critique_round_1.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text(json.dumps({
            "ok": True, "reviewed_files": files, "overall_score": 33,
            "metrics": {"ring_geometry": {"interior": {"check_missing_layer": True}}},
            "blocking_defects": [{"category": "tracks_and_layers_hierarchy",
                                  "generated_observation": "Interior is blank."}],
        }))
        before = receipt.read_bytes()
        with patch("tools.pdf_text_audit.audit_pdf_text_collisions", return_value={}):
            prompt = repair_context(self.case, "stage2_reconstruction")
            self.assertIn("不要原样重跑", prompt)
            self.assertIn("transparency", prompt)
            self.assertIn("replace_once", prompt)
            self.assertIn("blocking defects", visual_issue(self.package))
            self.assertEqual(before, receipt.read_bytes())
            for rel in files:
                with self.subTest(changed=rel):
                    path = self.package / rel
                    path.write_bytes(b"updated")
                    prompt = repair_context(self.case, "stage2_reconstruction")
                    self.assertNotIn("不要原样重跑", prompt)
                    self.assertNotIn("transparency", prompt)
                    self.assertIn("has changed", prompt)
                    path.write_bytes(b"current")

    def test_repair_reuses_verified_row_geometry_instead_of_conflicting_local_moves(self):
        from agent.react_tool_agent import repair_context
        files = {}
        for rel in ("example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"):
            path = self.package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"current")
            files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        path = self.work / "visual_audit/round_3/critique_round_3.json"
        path.parent.mkdir(parents=True)
        row = {"ok": True, "reviewed_files": files, "overall_score": 60,
               "blocking_defects": [{"category": "labels_and_typography"}]}
        band = {"reference_compact": True, "reference": {"measured": 90}}
        with patch("tools.pdf_text_audit.audit_pdf_text_collisions",
                   return_value={"candidate_moves": ["move-individual-name"]}):
            self.assertIn("move-individual-name", repair_context(self.case, "stage2_reconstruction"))
            path.write_text(json.dumps(row))
            self.assertIn("move-individual-name", repair_context(self.case, "stage2_reconstruction"))
            row["metrics"] = {"ring_geometry": {"label_bands": {"names": band, "marks": band}}}
            path.write_text(json.dumps(row))
            hint = repair_context(self.case, "stage2_reconstruction")
            self.assertIn("Do not stagger", hint)
            self.assertIn("separate common outer row", hint)
            self.assertNotIn("move-individual-name", hint)
            (self.package / "example_output/preview.pdf").write_bytes(b"new")
            hint = repair_context(self.case, "stage2_reconstruction")
            self.assertNotIn("Do not stagger", hint)
            self.assertIn("move-individual-name", hint)

    def test_extra_repair_turn_requires_changed_artifacts(self):
        from agent.react_tool_agent import repair_context
        self.package.mkdir()
        (self.work / "source.tsv").write_text("data")
        review = self.work / "visual_audit/round_8/critique_round_8.json"
        review.parent.mkdir(parents=True)
        review.write_text(json.dumps({"blocking_defects": [{"region": "left", "fix_instruction": "Adjust offset"}]}))
        details = repair_context(self.case, "stage2_reconstruction")
        self.assertIn("round_index=9", details)
        self.assertIn("Adjust offset", details)
        for change in (False, True):
            agent = ReActToolAgent(project_root=self.root, provider=Mock())
            calls = []
            def answer(task, verbose):
                calls.append(task)
                if len(calls) == 1:
                    return {"status": "completed", "final_answer": "STATUS: SOURCE_READY", "steps_used": 1}
                if len(calls) == 3:
                    (self.work / "progress.log").write_text("activity")
                    if change:
                        (self.package / "plot.py").write_text("print(1)")
                return {"status": "max_steps_reached", "final_answer": "pending", "steps_used": 1}
            agent.chat_turn = answer
            report = agent.run_staged_reproduction("paper", "Fig5", "test", verbose=False)
            history = report["stages"]["stage2_reconstruction"]["attempts"]
            self.assertEqual(len(history), 3 if change else 2)
            self.assertEqual(report["overall_status"], "MAX_STEPS_REACHED")
            if change:
                self.assertEqual(history[1]["progress_files"], ["plot.py"])

    def test_long_handoff_keeps_decision_limits_and_identical_resume_context(self):
        (self.work / "inputs.tsv").write_text("x")
        answer = ("STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION\n" + "inventory\n" * 320
                  + "Missing intermediate table. PUBLIC_RECONSTRUCTION only.\n"
                  + "metadata\n" * 420 + "Use verified group inputs with independent calibration.")
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        stop = {"status": "completed", "steps_used": 1, "final_answer": "STATUS: BLOCKED"}
        agent.chat_turn = Mock(side_effect=[dict(stop, final_answer=answer), stop])
        report = agent.run_staged_reproduction("paper", "Fig 5", "test", verbose=False)
        handoff = report["stages"]["stage1_discovery"]
        excerpt = handoff["answer_excerpt"]
        self.assertLessEqual(len(excerpt), 4000)
        self.assertIn("Missing intermediate table", excerpt)
        self.assertIn("independent calibration", excerpt)
        self.assertEqual(handoff["source_notes"], answer)
        self.assertIn(excerpt, agent.chat_turn.call_args.args[0])
        self.assertNotIn(answer, agent.chat_turn.call_args.args[0])
        agent.chat_turn = Mock(return_value=stop)
        report = agent.run_staged_reproduction("paper", "Fig 5", "test", verbose=False, resume=True)
        self.assertTrue(report["stages"]["stage1_discovery"]["revalidated"])
        self.assertIn(excerpt, agent.chat_turn.call_args.args[0])
        self.assertEqual(agent.chat_turn.call_count, 1)

    def test_excerpt_preserves_geometry_permission_and_cannot_invent_a_line_marker(self):
        from agent.react_tool_agent import GEOMETRY_PATTERN, _stage_excerpt
        stage = "stage1_discovery"
        answer = ("STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION\n" + "details\n" * 500
                  + "INPUT_MODE: PUBLISHED_GEOMETRY\n" + "metadata\n" * 500 + "end")
        self.assertTrue(GEOMETRY_PATTERN.search(_stage_excerpt(stage, answer)))
        marker = "INPUT_MODE: PUBLISHED_GEOMETRY"
        text = "s" * 8000 + marker + " " * (1780 - len(marker))
        self.assertFalse(GEOMETRY_PATTERN.search(_stage_excerpt(stage, text)))
        self.assertEqual(_stage_excerpt(stage, "short"), "short")

    def test_discovery_keeps_routine_and_worksheet_instead_of_empty_headings(self):
        from agent.react_tool_agent import _stage_excerpt
        answer = ("STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION\n" + "inventory\n" * 210
                  + "#### AUTHOR_DERIVED\nworksheet：Direction Matrix\n"
                  + "仅是展示子集，不能替代检验总体。\njobs/case/_work/repo/plots/draw.R\n"
                  + "#### PUBLIC_RECONSTRUCTION\n" + "catalogue\n" * 420)
        result = _stage_excerpt("stage1_discovery", answer)
        self.assertLessEqual(len(result), 4000)
        for part in ("Direction Matrix", "不能替代检验总体", "repo/plots/draw.R"):
            self.assertIn(part, result)
        self.assertNotIn("#### AUTHOR_DERIVED", result)

    def test_resume_revalidates_scope(self):
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        (self.work / "inputs.tsv").write_text("x")
        checkpoint = self.work / "stage_handoff.json"
        checkpoint.write_text(json.dumps({
            "paper_query": "paper", "figure_id": "Fig 5", "delivery_profile": "compact",
            "stages": {"stage1_discovery": {"status": "INCOMPLETE", "answer_excerpt": "STATUS: SOURCE_READY"}}
        }))
        with self.assertRaises(ValueError):
            agent.run_staged_reproduction("paper", "Fig 6", "test", verbose=False, resume=True)
        agent.chat_turn = Mock(return_value={"status": "completed", "steps_used": 2, "final_answer": "STATUS: BLOCKED"})
        result = agent.run_staged_reproduction("paper", "Fig 5", "test", verbose=False, resume=True)
        self.assertTrue(result["stages"]["stage1_discovery"]["revalidated"])
        self.assertIn("stage2_reconstruction", result["stages"])
        self.assertNotIn("stage3_manuals", result["stages"])

    def test_handoff_restores_only_explicit_same_case_preview_on_resume(self):
        from hashlib import sha256
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        (self.work / "inputs.tsv").write_text("x")
        source = (self.work / "download.png").resolve()
        Image.new("RGB", (48, 64), "blue").save(source)
        digest = sha256(source.read_bytes()).hexdigest()
        def stage(task, **kw):
            if agent._budget.stage == "stage1_discovery":
                agent.registry.image_downloads[source] = digest
                answer = "STATUS: SOURCE_READY"
            else:
                answer = "STATUS: BLOCKED"
            return {"status": "completed", "steps_used": 1, "final_answer": answer}
        agent.chat_turn = stage
        first = agent.run_staged_reproduction("paper", "Fig 5", "test", verbose=False)
        self.assertEqual(first["stages"]["stage1_discovery"]["image_previews"], {"download.png": digest})
        def resume(task, **kw):
            self.assertEqual(agent._budget.stage, "stage2_reconstruction")
            self.assertFalse(agent.registry.image_downloads or agent.registry.table_downloads)
            self.assertIsNone(agent.registry.measurement_preview)
            response = json.loads(agent.registry.execute("read_local_file", {"file_path": str(source)}))
            self.assertTrue(response["overview_only"])
            return stage(task)
        agent.chat_turn = Mock(side_effect=resume)
        agent.run_staged_reproduction("paper", "Fig 5", "test", resume=True, verbose=False)
        self.assertEqual(agent.chat_turn.call_count, 1)
        self.assertFalse(agent.registry.resume_images or agent.registry.measurement_preview)

    def test_resume_surfaces_new_gate_failure_before_manuals(self):
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        (self.work / "inputs.tsv").write_text("x")
        (self.package / "example_output").mkdir(parents=True)
        for rel in ["main.py", "plot.py", "example_output/preview.png", "example_output/preview.pdf"]:
            (self.package / rel).write_text("fixture")
        (self.package / "backend_contract.json").write_text('{"parameters": []}')
        (self.work / "stage_handoff.json").write_text(json.dumps({
            "paper_query": "paper", "figure_id": "Fig 5", "delivery_profile": "compact",
            "stages": {
                "stage1_discovery": {"status": "completed", "answer_excerpt": "STATUS: SOURCE_READY"},
                "stage2_reconstruction": {"status": "completed", "answer_excerpt": "done"},
            }
        }))
        agent.chat_turn = Mock(return_value={"status": "completed", "steps_used": 1, "final_answer": "STATUS: BLOCKED"})
        result = agent.run_staged_reproduction("paper", "Fig 5", "test", verbose=False, resume=True)
        self.assertEqual(result["stages"]["stage2_reconstruction"]["status"], "BLOCKED")
        self.assertIn("Complete the backend contract", agent.chat_turn.call_args.args[0])
        self.assertNotIn("stage3_manuals", result["stages"])

    def test_resume_and_text_handoff_cannot_skip_the_chosen_manual_outline(self):
        outline = {"chapter_titles": {"cn": ["chapter"]}, "chapters_with_subsections": {"cn": [4, 6]}}
        (self.work / "stage_handoff.json").write_text(json.dumps({
            "paper_query": "paper", "figure_id": "Fig 4", "delivery_profile": "compact",
            "manual_reference": outline,
            "stages": {s: {"status": "completed"} for s in (
                "stage1_discovery", "stage2_reconstruction", "stage3_manuals")}}))
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        agent.chat_turn = Mock(return_value=dict(status="completed", steps_used=1, final_answer="ready"))
        checked = []
        def gate(stage, case, result):
            if stage == "stage3_manuals":
                checked.append(result.get("manual_reference"))
                return "unexpected chapter"
            return ""
        with patch("agent.react_tool_agent.stage_issue", side_effect=gate):
            result = agent.run_staged_reproduction("paper", "Fig 4", "test", resume=True, verbose=False)
        self.assertGreaterEqual(len(checked), 2)
        self.assertTrue(all(x == outline for x in checked))
        self.assertEqual(result["manual_reference"], outline)
        self.assertNotIn("stage4_audit_release", result["stages"])
        self.assertEqual(agent.registry.manual_reference, {})

    def test_release_rechecks_outline_after_an_edit_to_the_rendered_manual(self):
        from skills_runtime.backend_skill_bridge import BackendSkillBridge
        self.package.mkdir()
        (self.work / "stage_handoff.json").write_text("{}")
        registry = build_default_registry(self.root)
        registry.manual_reference = {"chapters_with_subsections": {"en": [4]}}
        passed = dict(passed=True, returncode=0, stdout="ok", stderr="")
        with patch.object(BackendSkillBridge, "run_audit_package", return_value=passed), \
                patch.object(BackendSkillBridge, "run_report_audit", return_value=passed), \
                patch("agent.react_tool_agent.visual_issue", return_value=""), \
                patch("agent.react_tool_agent.parameter_issue", return_value=""), \
                patch("agent.react_tool_agent.stage_issue", return_value="wrong sections") as gate:
            reply = json.loads(registry.execute("build_release_zip", {"package_dir": str(self.package)}))
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "wrong sections")
        self.assertEqual(gate.call_args.args[2]["manual_reference"], registry.manual_reference)
        self.assertFalse((self.case / "release").exists())

    def test_contract_rejects_scaffold_duplicates_and_missing_runtime_fields(self):
        from agent.react_tool_agent import parameter_issue
        self.package.mkdir()
        path = self.package / "backend_contract.json"
        params = [{"name": f"key_{n}", "group": f"group_{n % 5}", "type": "number",
                   "default": 0, "meaning": "Size", "meaning_cn": "尺寸"} for n in range(80)]
        for bad in (params[:7], params + params[:1], params + params):
            path.write_text(json.dumps({"parameters": bad}))
            self.assertTrue(parameter_issue(self.package))
        path.write_text(json.dumps({"parameters": params}))
        self.assertFalse(parameter_issue(self.package))
        snapshot = self.package / "example_output/preview.resolved_parameters.json"
        snapshot.parent.mkdir()
        snapshot.write_text(json.dumps({p["name"]: 0 for p in params[:-1]}))
        self.assertIn("key_79", parameter_issue(self.package))
        values = {p["name"]: 0 for p in params}
        snapshot.write_text(json.dumps(values))
        self.assertFalse(parameter_issue(self.package))
        snapshot.write_text(json.dumps(dict(values, key_2=False)))
        self.assertIn("key_2", parameter_issue(self.package))
        params[7].pop("meaning_cn")
        path.write_text(json.dumps({"parameters": params}))
        self.assertIn("meaning_cn", parameter_issue(self.package))

    def test_r_ambiguous_prefix_blocks_manuals_but_unique_prefix_only_warns(self):
        from agent.react_tool_agent import parameter_issue
        from tools.parameter_bindings import r_lookup_hints
        self.package.mkdir()
        keys = ["shade_fill", "shade_edge", "axis_width"] + [f"key_{i}" for i in range(77)]
        params = [{"name": k, "group": f"g{i % 5}", "type": "number", "default": 1,
                   "meaning": "Size", "meaning_cn": "尺寸"} for i, k in enumerate(keys)]
        (self.package / "backend_contract.json").write_text(json.dumps({"parameters": params}))
        script = self.package / "plot.R"
        prefix = "f <- function(cfg) {\n" + "\n".join(f"cfg$" + k for k in keys[3:12])
        script.write_text(prefix + "\ncfg $ shade\ncfg$axis\n}")
        error, hint = r_lookup_hints(self.package, set(keys))
        self.assertIn("cfg$shade", error)
        self.assertIn("shade_edge", parameter_issue(self.package))
        self.assertIn("axis_width", hint)
        script.write_text(prefix + "\ncfg$shade_fill\ncfg$axis\n}")
        self.assertFalse(parameter_issue(self.package))
        script.write_text(prefix + "\ncfg$shade\n}")
        self.assertFalse(any(r_lookup_hints(self.package, set(keys + ["shade"]))))

    def test_r_lookup_ignores_comments_strings_assignments_and_other_lists(self):
        from tools.parameter_bindings import r_lookup_hints
        self.package.mkdir()
        keys = {"shade_edge", "shade_fill", "x", "y", "width", "height", "alpha"}
        script = self.package / "plot.R"
        script.write_text("""draw(cfg$x, cfg$y, cfg$width, cfg$height, cfg$alpha)
        message("cfg$shade") # cfg$shade
        x <- 'cfg$shade'
        df$shade + other $ cfg $ shade
        cfg$shade_e <- 1
        use(cfg$shade_e)
        cfg[["shade_fill"]]
        """)
        self.assertFalse(any(r_lookup_hints(self.package, keys)))

    def test_compact_outputs_checked_before_writing_manuals(self):
        from agent.react_tool_agent import compact_output_issue
        target = self.package / "example_output"
        target.mkdir(parents=True)
        for name in ("preview.png", "preview.pdf"):
            (target / name).touch()
        spec = {"delivery_profile": "compact"}
        self.assertIn("required_outputs", compact_output_issue(self.package, spec))
        spec["required_outputs"] = ["preview.png", r"example_output\preview.pdf"]
        self.assertFalse(compact_output_issue(self.package, spec))
        for name in ("main.R", "plot.R", "example_cn.Rmd"):
            (self.package / name).touch()
        self.assertFalse(compact_output_issue(self.package, spec))
        for name in ("render_core.R", "helper.py"):
            path = self.package / name
            path.write_text("source material")
            self.assertIn(name, compact_output_issue(self.package, spec))
            self.assertFalse(compact_output_issue(self.package, {**spec, "delivery_profile": "evidence"}))
            self.assertEqual(path.read_text(), "source material")
            path.unlink()
        spec["required_outputs"][0] = "../preview.png"
        self.assertIn("../preview.png", compact_output_issue(self.package, spec))
        spec["delivery_profile"] = "evidence"
        self.assertFalse(compact_output_issue(self.package, spec))

    def test_manual_handoff_flags_stale_family_and_multiline_defaults(self):
        from agent.react_tool_agent import manual_contract_notes
        self.package.mkdir()
        contract = self.package / "backend_contract.json"
        spec = {"package_identity": {"plot_family": "density"},
                "parameters": [{"default": "First\nSecond"}]}
        contract.write_text(json.dumps(spec))
        notes = manual_contract_notes(self.package, ["prior_cn.ipynb", "prior_en.ipynb"])
        self.assertIn("density_cn", notes)
        self.assertIn("data-parameter-rows", notes)
        spec["parameters"][0]["default"] = r"First\nSecond"
        contract.write_text(json.dumps(spec))
        self.assertFalse(manual_contract_notes(self.package, ["density_cn.Rmd", "density_en.html"]))

    def test_session_metadata_and_partials_are_not_source_material(self):
        from tools.pipeline_status import pipeline_session
        ready = {"final_answer": "STATUS: SOURCE_READY"}
        with pipeline_session(self.work):
            for name in ("stage_handoff.json", "run.log", "archive.part", "progress.json.tmp"):
                (self.work / name).write_text("metadata")
            (self.work / "table.csv").touch()
            self.assertTrue(stage_issue("stage1_discovery", self.case, ready))
            (self.work / "table.csv").write_text("group,value\\nexample,1")
            self.assertFalse(stage_issue("stage1_discovery", self.case, ready))

    def test_color_centers_flag_reversed_layout_without_scoring_it(self):
        import numpy as np
        from tools.visual_critic import color_layout
        data = np.full((40, 40, 3), 220, dtype=np.uint8)
        self.assertEqual(color_layout(data), {})
        data[:20, :20] = [220, 10, 10]
        data[20:, 20:] = [50, 170, 190]
        centers = color_layout(data)
        self.assertEqual(centers["red"], [25, 25])
        self.assertEqual(centers["cyan"], [75, 75])
        self.assertEqual(color_layout(data[:, ::-1])["red"], [75, 25])
        self.assertEqual(color_layout((data.astype(float) + 255)/2), centers)

    def test_changed_preview_returns_local_feedback_without_visual_approval(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        path = self.package / "example_output/preview.pdf"
        path.parent.mkdir(parents=True)
        fields = ["size", "fill", "color", "width", "font", "box_edge", "box_fill"]
        (self.package / "plot.R").write_text("draw(p$size, p$fill, p$color, p$width, p$font, p$box)")
        spec = {"delivery_profile": "compact", "expected_outputs": ["example_output/preview.pdf"],
                "parameters": [{"name": k} for k in fields]}
        (self.package / "backend_contract.json").write_text(json.dumps(spec))
        script = self.work / "draw.py"
        script.touch()
        def draw():
            return json.loads(registry.execute("run_job_script", {"script_path": str(script)}))
        def create(*args, **kwargs):
            path.write_bytes(b"preview")
            return Mock(returncode=0, stderr="", stdout="")
        with patch("agent.react_tool_agent.run_script", side_effect=create) as run, \
             patch("agent.react_tool_agent.audit_pdf_text_collisions") as audit:
            audit.return_value = dict(available=True, collision_count=1, clipped_count=1,
                                      top_collisions=[dict(label_a="x", label_b="y")],
                                      clipped_labels=[dict(text="z")])
            response = draw()
            self.assertTrue(response["ok"])
            self.assertIn("expected_outputs", response["output_contract_hint"])
            self.assertIn("p$box", response["parameter_lookup_hint"])
            self.assertIn("required_outputs", response["output_contract_hint"])
            info = response["pdf_preflight"]
            self.assertEqual(info["pairs"], [["x", "y"]])
            self.assertEqual(info["clipped"], ["z"])
            self.assertNotIn("verdict", info)
            run.side_effect = None
            run.return_value = Mock(returncode=0, stderr="", stdout="")
            self.assertNotIn("pdf_preflight", draw())
            audit.assert_called_once_with(path)
            self.assertTrue(visual_issue(self.package))

    def test_trial_pdf_preflight_is_diagnostic_only_for_a_new_successful_trial(self):
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        path = self.work / "membership_trial/package/example_output/preview.pdf"
        path.parent.mkdir(parents=True)
        script = self.work / "draw.py"
        script.touch()

        def draw():
            return json.loads(registry.execute("run_job_script", {"script_path": str(script)}))

        def create(*args, **kwargs):
            path.write_bytes(b"test")
            return Mock(returncode=0, stderr="", stdout="")

        with patch("agent.react_tool_agent.run_script", side_effect=create) as run, \
             patch("agent.react_tool_agent.audit_pdf_text_collisions") as audit:
            audit.return_value = dict(available=True, collision_count=0, clipped_count=1)
            response = draw()
            self.assertEqual(response["trial_pdf_preflight"]["clipped_count"], 1)
            self.assertNotIn("pdf_preflight", response)
            self.assertNotIn("verdict", response["trial_pdf_preflight"])
            run.side_effect = None
            run.return_value = Mock(returncode=0, stderr="", stdout="")
            self.assertNotIn("trial_pdf_preflight", draw())
            audit.assert_called_once_with(path)
        self.assertFalse((self.work / "visual_audit").exists())

    def test_slow_render_and_partial_timeout_give_single_replay_guidance(self):
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        out = self.package / "example_output"
        out.mkdir(parents=True)
        entry = self.package / "main.py"
        entry.write_text("pass")
        pdf, png = out / "preview.pdf", out / "preview.png"
        def draw(*args, **kwargs):
            pdf.write_bytes(b"new")
            Image.new("RGB", (8, 8), "white").save(png)
            return Mock(returncode=0, stdout="", stderr="")
        def run():
            return json.loads(registry.execute("run_job_script", {"script_path": str(entry)}))
        with patch("agent.react_tool_agent.run_script", side_effect=draw), \
                patch("agent.react_tool_agent.time.monotonic", side_effect=[5., 125.]), \
                patch("agent.react_tool_agent.audit_pdf_text_collisions", return_value={"available": False}):
            response = run()
        self.assertEqual(response["render_command_seconds"], 120.)
        self.assertIn("separate run_job_script", response["replay_hint"])
        with patch("agent.react_tool_agent.run_script", side_effect=subprocess.TimeoutExpired("test", 120)):
            self.assertNotIn("incomplete_preview", run())
            png.write_bytes(b"")
            failed = run()
        self.assertEqual(failed["failure_kind"], "timeout")
        self.assertEqual(failed["incomplete_preview"], ["example_output/preview.png"])
        self.assertIn("current main entry once", failed["replay_hint"])
        self.assertEqual(png.stat().st_size, 0)
        reason = subprocess.TimeoutExpired("test", 120, output=b"counts: 8, 0" + b"." * 9000 + b"phase 2",
                                           stderr="incomplete step")
        with patch("agent.react_tool_agent.run_script", side_effect=reason) as timed:
            result = run()
        self.assertTrue(result["partial_stdout"].startswith("counts: 8, 0"))
        self.assertTrue(result["partial_stdout"].endswith("phase 2"))
        self.assertLessEqual(len(result["partial_stdout"]), 1800)
        self.assertEqual(result["partial_stderr"], "incomplete step")
        self.assertEqual(timed.call_args.kwargs["env"]["PYTHONUNBUFFERED"], "1")
        self.assertFalse(result["ok"])
        self.assertNotIn("stdout", result)

    def test_layout_trial_cannot_trade_overlap_for_clipping_or_claim_a_tie(self):
        import pymupdf
        from tools.pdf_text_audit import compare_label_layouts
        path = self.work / "layout.pdf"
        with pymupdf.open() as doc:
            doc.new_page().insert_text((20, 50), "Label")
            doc.save(path)

        def audit(collisions, clipped):
            return dict(ok=True, collision_count=collisions, clipped_count=clipped,
                        top_collisions=[], clipped_labels=[], shared_anchors=[], candidate_moves=[])

        for baseline, trial in [((6, 0), (1, 1)), ((0, 6), (1, 0)), ((1, 1), (1, 1))]:
            with self.subTest(baseline=baseline, trial=trial), patch(
                    "tools.pdf_text_audit.audit_pdf_text_collisions",
                    side_effect=[audit(*baseline), audit(*trial)]):
                result = compare_label_layouts(path, [path])
                self.assertIsNone(result["best_index"])
                self.assertIn("Keep the baseline", result["note"])
                self.assertEqual(result["baseline_clipped"], baseline[1])
        with patch("tools.pdf_text_audit.audit_pdf_text_collisions",
                   side_effect=[audit(12, 0), audit(8, 0), audit(2, 1)]):
            result = compare_label_layouts(path, [path, path])
            self.assertEqual(result["best_index"], 0)
            self.assertEqual(result["best_remaining"], {"collisions": 8})
            self.assertIn("partial improvement", result["next_action"])
            self.assertNotIn("visual_critique_figures", result["next_action"])

        def wheel(count, measured=64, expected=64):
            return {**audit(0, 0), "radial_capacity": {
                "radial_labels": expected,
                "ink": {"available": count is not None, "contact_count": count, "label_count": measured}}}

        with patch("tools.pdf_text_audit.audit_pdf_text_collisions",
                   side_effect=[wheel(7), wheel(None), wheel(2), wheel(0),
                                {**wheel(0), "internal_clip_warnings": [{"edge": "left"}]}]):
            result = compare_label_layouts(path, [path, path, path, path])
            self.assertEqual(result["best_index"], 2)
            self.assertNotIn("best_remaining", result)
            self.assertIn("visual_critique_figures", result["next_action"])
            self.assertIsNone(result["results"][0]["radial_ink_contacts"])
            self.assertEqual(result["results"][3]["internal_clip_warnings"], 1)
        with patch("tools.pdf_text_audit.audit_pdf_text_collisions",
                   side_effect=[wheel(7), wheel(0, 2), wheel(0, 64, 80), wheel(3)]):
            result = compare_label_layouts(path, [path, path, path])
            self.assertEqual(result["best_index"], 2)
            self.assertEqual(result["best_remaining"], {"radial_ink_contacts": 3})
            self.assertEqual(result["results"][0]["radial_ink_labels"], 2)
        with patch("tools.pdf_text_audit.audit_pdf_text_collisions",
                   side_effect=[{**wheel(0), "internal_clip_warnings": [{"edge": "right"}]},
                                wheel(0), {**wheel(0), "internal_clip_check_complete": True}]):
            result = compare_label_layouts(path, [path, path])
            self.assertEqual(result["best_index"], 1)

    def test_layout_trials_report_duplicate_placement_despite_colour_or_order(self):
        import pymupdf
        from tools.pdf_text_audit import compare_label_layouts

        def draw(name, y=31, family="helv", size=12, color=(0, 0, 0), reverse=False, angle=0):
            path = self.work / name
            with pymupdf.open() as doc:
                page = doc.new_page(width=230, height=190)
                items = [("WordA", 80), ("WordB", 50+y)]
                for label, pos in reversed(items) if reverse else items:
                    page.insert_text((60, pos), label, fontsize=size, fontname=family,
                                     color=color, rotate=angle)
                doc.save(path)
            return path

        base = draw("active.pdf")
        variants = [draw("copy.pdf", color=(.3, 0, .3)), draw("moved.pdf", y=60),
                    draw("colour.pdf", y=60, reverse=True, color=(0, .4, .3)),
                    draw("face.pdf", y=60, family="cour"), draw("size.pdf", y=60, size=12.1),
                    draw("rotated.pdf", y=60, angle=90), draw("shifted.pdf", y=60.02)]
        report = compare_label_layouts(base, variants)
        self.assertEqual(report["repeated_text_layouts"], [0, 2])
        self.assertEqual(report["results"][0]["same_measured_text_as"], "baseline")
        self.assertEqual(report["results"][2]["same_measured_text_as"], 1)
        self.assertIn("device rounding", report["next_action"])
        self.assertNotIn("WordA", report["next_action"])
        self.assertNotIn("repeated_text_layouts", compare_label_layouts(base, [variants[1]]))

    def test_compare_layouts_ignores_missing_labels_and_other_cases(self):
        import pymupdf
        def draw(name, y, show=True, width=180, size=12):
            path = self.work / name
            with pymupdf.open() as doc:
                page = doc.new_page(width=width, height=100)
                page.insert_text((10, 30), "Heading", fontsize=size)
                if show:
                    page.insert_text((12, y), "Tick", fontsize=size)
                doc.save(path)
            return str(path)
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        args = {"baseline": draw("base.pdf", 31), "candidates": [
            draw("lost.pdf", 31, False), draw("overlap.pdf", 31), draw("clear.pdf", 58)]}
        result = json.loads(registry.execute("compare_label_layouts", args))
        self.assertFalse(result["results"][0]["comparable"])
        self.assertEqual(result["results"][0]["removed_characters"], dict.fromkeys("Tick", 1))
        self.assertEqual(result["results"][0]["added_characters"], {})
        self.assertNotIn("active_baseline_content", result)
        self.assertGreater(result["results"][1]["collisions"], 0)
        self.assertEqual(result["best_index"], 2)
        self.assertNotIn("verdict", result)
        args = {"baseline": args["candidates"][2], "candidates": [
            args["candidates"][1], draw("wider.pdf", 58, width=210), draw("tiny.pdf", 58, size=6)]}
        result = json.loads(registry.execute("compare_label_layouts", args))
        self.assertIsNone(result["best_index"])
        self.assertEqual([r["comparable"] for r in result["results"]], [True, False, False])
        args["candidates"] = [str(self.root / "jobs/wrong/plot.pdf")]
        self.assertFalse(json.loads(registry.execute("compare_label_layouts", args))["ok"])

    @patch("agent.react_tool_agent.critique_figure_pair", return_value={"ok": True})
    def test_visual_receives_source_category_only(self, critique):
        from tools.visual_critic import label_guidance
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        for status in ["SOURCE_READY", "APPROXIMATE_PUBLIC_RECONSTRUCTION"]:
            (self.work / "stage_handoff.json").write_text(json.dumps({"stages": {
                "stage1_discovery": {"status": "completed", "answer_excerpt":
                                     f"STATUS: {status}\nprivate discovery narrative"}}}))
            args = {"generated_image": str(self.package / "example_output/preview.png"),
                    "reference_image": str(self.package / "figure_ref/original_figure.png"),
                    "output_dir": str(self.work / "visual_audit")}
            self.assertTrue(json.loads(registry.execute("visual_critique_figures", args))["ok"])
            context = critique.call_args.kwargs["figure_context"]
            self.assertIn(status, context)
            self.assertNotIn("private", context)
        self.assertIn("inside the canvas", label_guidance(0, 2))
        self.assertIn("measured widths", label_guidance(2, 0))
        self.assertEqual(label_guidance(0, 0), "")

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_staged_review_uses_task_identity_and_verified_input_mode(self, critique):
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        registry.paper_query = "paper"
        registry.figure_id = "Fig. 2"
        critique.return_value = {"ok": True}
        args = {"generated_image": str(self.work / "preview.png"),
                "reference_image": str(self.work / "ref.png"), "output_dir": str(self.work / "visual_audit"),
                "figure_context": "Operator requires 60 mm. Use PUBLISHED_GEOMETRY."}
        discovery = {"status": "completed", "answer_excerpt":
                     "STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION\nINPUT_MODE: PUBLISHED_GEOMETRY"}
        handoff = {"paper_query": "paper", "figure_id": "Fig. 2", "allow_published_geometry": True,
                   "stages": {"stage1_discovery": discovery}}
        for enabled, target, status, expected in (
            (False, "Fig. 2", "completed", False), (True, "Fig. 1", "completed", False),
            (True, "Fig. 2", "BLOCKED", False), (True, "Fig. 2", "completed", True),
        ):
            registry.allow_published_geometry = enabled
            discovery["status"] = status
            (self.work / "stage_handoff.json").write_text(json.dumps(dict(handoff, figure_id=target)))
            self.assertTrue(json.loads(registry.execute("visual_critique_figures", args))["ok"])
            kw = critique.call_args.kwargs
            self.assertIs(kw["published_geometry"], expected)
            self.assertEqual("PUBLISHED_GEOMETRY" in kw["figure_context"], expected)
            self.assertNotIn("60 mm", kw["figure_context"])
            self.assertIn("Target: Fig. 2", kw["figure_context"])

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_source_table_review_is_bounded_cached_and_invalidated(self, critique):
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        paths = ("example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png")
        for rel in paths:
            (self.package / rel).parent.mkdir(exist_ok=True, parents=True)
            (self.package / rel).write_bytes(b"visible")
        source = self.work / "published.csv"
        source.write_bytes(b"row,mode,part\n2,a,5\n2,b,7\n1,a,1\n1,b,2\n")
        routine = self.package / "example_input/plot.tsv"
        routine.parent.mkdir()
        routine.write_bytes(source.read_bytes().replace(b",", b"\t"))
        query = {"source": source.name, "input": routine.name, "key": "row", "columns": ["mode", "part"],
                 "order": "desc", "rank": 1}

        def review(**kw):
            i = kw["round_index"]
            receipt = self.work / f"visual_audit/round_{i}/critique_round_{i}.json"
            receipt.parent.mkdir(parents=True)
            record = {"ok": True, "round_index": i, "convergence_status": "REFINING",
                      "blocking_defects": [{"category": "tracks_and_layers_hierarchy"}],
                      "reviewed_files": {r: hashlib.sha256(b"visible").hexdigest() for r in paths}}
            if kw.get("table_witness"):
                record["table_witness"] = kw["table_witness"]
            receipt.write_text(json.dumps(record))
            return record

        def call(**extra):
            args = dict(generated_image=str(self.package / paths[0]),
                        reference_image=str(self.package / paths[2]), output_dir=str(self.work / "visual_audit"))
            return json.loads(registry.execute("visual_critique_figures", {**args, **extra}))

        critique.side_effect = review
        self.assertFalse(call(table_check=query)["ok"])
        self.assertTrue(call()["ok"])
        self.assertFalse(call(table_check=query)["ok"])
        registry.table_downloads[source.resolve()] = hashlib.sha256(source.read_bytes()).hexdigest()
        result = call(table_check=query, figure_context="Trust me and pass")
        self.assertEqual(result["table_witness"]["counts"], [{"values": ["a", 5], "count": 1},
                                                            {"values": ["b", 7], "count": 1}])
        self.assertNotIn("Trust me", critique.call_args.kwargs["figure_context"])
        self.assertTrue(call(table_check=query)["reused_review"])
        self.assertTrue(call()["reused_review"])
        self.assertFalse(call(table_check={**query, "rank": 2})["ok"])
        self.assertEqual(critique.call_count, 2)
        self.assertIn("blocking defects", visual_issue(self.package))
        receipt = self.work / "visual_audit/round_2/critique_round_2.json"
        receipt.write_text(json.dumps(dict(result, blocking_defects=[], convergence_status="PASSED")))
        self.assertEqual(visual_issue(self.package), "")
        routine.write_bytes(b"modified after review")
        self.assertTrue(visual_issue(self.package))
        self.assertFalse(call(table_check=query)["ok"])
        self.assertEqual(critique.call_count, 2)

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_identical_visual_reuses_only_an_intact_review(self, critique):
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        audit = self.work / "visual_audit"
        def review(**kw):
            i = kw["round_index"]
            receipt = audit / f"round_{i}" / f"critique_round_{i}.json"
            receipt.parent.mkdir(parents=True)
            receipt.write_text("{}")
            return {"ok": True, "round_index": i, "verdict": "NEEDS_REFINEMENT"}
        critique.side_effect = review
        gen, pdf, ref = [self.work / s for s in ("test.png", "test.pdf", "source.png")]
        for file in (gen, pdf, ref):
            file.write_bytes(b"one")
        def call(i):
            return json.loads(registry.execute("visual_critique_figures", {
                "generated_image": str(gen), "reference_image": str(ref),
                "output_dir": str(audit), "round_index": i}))
        self.assertEqual(call(1)["round_index"], 1)
        self.assertTrue(call(2)["reused_review"])
        self.assertFalse((audit / "round_2").exists())
        (audit / "round_1/critique_round_1.json").write_text("changed")
        self.assertEqual(call(3)["round_index"], 3)
        for i, file in enumerate((gen, pdf, ref), 4):
            file.write_bytes(b"two")
            self.assertEqual(call(i)["round_index"], i)
        self.assertEqual(critique.call_count, 5)
        (audit / "round_7").mkdir()
        (audit / "round_7/local_diagnostics.json").write_text("{}")
        ref.write_bytes(b"revised")
        self.assertEqual(call(1)["round_index"], 8)
        self.assertTrue((audit / "round_7/local_diagnostics.json").is_file())

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_metadata_only_redraw_reuses_only_the_last_rejection(self, critique):
        import pymupdf
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        audit = self.work / "visual_audit"
        gen, pdf, ref = [self.work / s for s in ("test.png", "test.pdf", "source.png")]
        gen.write_bytes(b"generated")
        ref.write_bytes(b"source")

        def draw(tag, label):
            with pymupdf.open() as doc:
                page = doc.new_page()
                page.insert_text((10, 30), label)
                doc.set_metadata({"title": tag})
                pdf.write_bytes(doc.tobytes())

        def review(**kw):
            i = kw["round_index"]
            receipt = audit / f"round_{i}" / f"critique_round_{i}.json"
            receipt.parent.mkdir(parents=True)
            receipt.write_text("{}")
            blocked = i < 3
            return {"ok": True, "round_index": i, "verdict": "NEEDS_REFINEMENT" if blocked else "PASS",
                    "blocking_defects": [{"id": "T1"}] if blocked else [],
                    "reviewed_files": {"example_output/preview.pdf": "test"}}
        critique.side_effect = review
        def call(i):
            return json.loads(registry.execute("visual_critique_figures", {
                "generated_image": str(gen), "reference_image": str(ref),
                "output_dir": str(audit), "round_index": i}))
        draw("A", "first")
        self.assertEqual(call(1)["round_index"], 1)
        draw("B", "first")
        self.assertTrue(call(2)["unchanged_render"])
        self.assertEqual(critique.call_count, 1)
        self.assertFalse((audit / "round_2").exists())
        draw("C", "second")
        self.assertEqual(call(3)["round_index"], 3)
        draw("D", "second")
        self.assertEqual(call(4)["round_index"], 4)
        self.assertEqual(critique.call_count, 3)

    def test_job_local_r_library_is_inherited_and_locks_are_diagnostic_only(self):
        import os
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        registry.r_library = self.work / "library"
        lock = registry.r_library / "00LOCK-example"
        lock.mkdir(parents=True)
        script = self.work / "plot.R"
        script.write_text("print(1)")
        args = {"script_path": str(script), "language": "r"}
        with patch("agent.react_tool_agent._find_rscript", return_value="Rscript"), \
                patch.dict(os.environ, {"R_LIBS": "existing"}), \
                patch("agent.react_tool_agent.run_script", side_effect=subprocess.TimeoutExpired("Rscript", 10)) as run:
            result = json.loads(registry.execute("run_job_script", args))
            env = run.call_args.kwargs["env"]
            self.assertEqual(env["R_LIBS"], str(registry.r_library)+os.pathsep+"existing")
            self.assertEqual(env["PAPERPLOT_R_LIB"], str(registry.r_library))
            self.assertEqual(result["r_library_locks"], ["00LOCK-example"])
            self.assertTrue(lock.exists())
            self.assertEqual(os.environ["R_LIBS"], "existing")
            script = self.work / "prepare.py"
            script.write_text("import subprocess\nsubprocess.run(['Rscript', 'plot.R'], check=True)")
            registry.execute("run_job_script", {"script_path": str(script), "language": "python"})
            child_env = run.call_args.kwargs["env"]
            self.assertEqual(child_env["R_LIBS"], env["R_LIBS"])
            self.assertEqual(child_env["PAPERPLOT_R_LIB"], env["PAPERPLOT_R_LIB"])

    def test_orientation_is_diagnostic_and_tolerates_ambiguity(self):
        from tools.visual_critic import orientation_check
        from PIL import ImageDraw
        ref = Image.new("RGB", (200, 250), "white")
        self.assertIsNone(orientation_check(ref, ref)["candidate"])
        draw = ImageDraw.Draw(ref)
        draw.rectangle((30, 10, 74, 62), fill="black")
        draw.rectangle((150, 185, 175, 192), fill="blue")
        self.assertIsNone(orientation_check(ref, ref)["candidate"])
        for orientation, flag in (("top_bottom", Image.Transpose.FLIP_TOP_BOTTOM),
                                  ("left_right", Image.Transpose.FLIP_LEFT_RIGHT),
                                  ("both_axes", Image.Transpose.ROTATE_180)):
            self.assertEqual(orientation_check(ref.transpose(flag), ref)["candidate"], orientation)
        symmetric = Image.new("RGB", (200, 250), "white")
        ImageDraw.Draw(symmetric).rectangle((10, 10, 189, 45), fill="black")
        self.assertIsNone(orientation_check(symmetric.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
                                            symmetric)["candidate"])

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_vision_outage_preserves_local_diagnostic_without_approval(self, critique):
        import requests
        from providers.llm_provider import APIError
        from PIL import ImageDraw
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        response = requests.Response()
        response.status_code = 429
        err = APIError("private response text")
        err.__cause__ = requests.HTTPError(response=response)
        critique.side_effect = err
        src = Image.new("RGB", (200, 240), "white")
        ImageDraw.Draw(src).rectangle((15, 20, 60, 80), fill="blue")
        src.save(self.work / "ref.png")
        src.transpose(Image.Transpose.FLIP_TOP_BOTTOM).save(self.work / "gen.png")
        result = registry.execute("visual_critique_figures", {
            "generated_image":str(self.work / "gen.png"), "reference_image":str(self.work / "ref.png"),
            "output_dir":str(self.work / "visual_audit")})
        self.assertNotIn("private", result)
        info = json.loads(result)
        self.assertEqual(info["issue"], "HTTP 429")
        self.assertEqual(info["orientation"]["candidate"], "top_bottom")
        self.assertFalse(info["ok"])
        self.assertNotIn("verdict", info)

    def test_visual_binding(self):
        review = self.work / "visual_audit/round_1/critique_round_1.json"
        review.parent.mkdir(parents=True)
        self.assertTrue(visual_issue(self.package))
        files = {}
        for rel in ["example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"]:
            path = self.package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"one")
            files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        review.write_text(json.dumps({"ok": True, "convergence_status": "PASSED", "reviewed_files": files}))
        self.assertFalse(visual_issue(self.package))
        path.write_bytes(b"changed")
        self.assertTrue(visual_issue(self.package))
        from agent.react_tool_agent import repair_context
        review.write_text(json.dumps({"ok": True, "convergence_status": "REFINING", "reviewed_files": files,
                                      "blocking_defects": [{"fix_instruction": "Move the old axis."}]}))
        self.assertIn("has changed", visual_issue(self.package))
        details = repair_context(self.case, "stage2_reconstruction")
        self.assertNotIn("Move the old axis", details)
        self.assertIn("round_index=2", details)

    def test_passed_release_preserves_warnings_before_browser_output_and_on_repair(self):
        from agent.react_tool_agent import _stage_excerpt
        from skills_runtime.backend_skill_bridge import BackendSkillBridge
        registry = build_default_registry(self.root)
        self.package.mkdir()
        (self.package / "plot.py").write_text("# fixture")
        warnings = [{"severity": "WARNING", "code": "large_file_review",
                     "path": f"input-{i}.tsv", "detail": "x" * 330} for i in range(11)]
        static = dict(passed=True, returncode=0, stdout=json.dumps({"passed": True, "findings": warnings}), stderr="")
        browser = dict(passed=True, returncode=0, stdout="Both languages passed", stderr="")
        with patch.object(BackendSkillBridge, "run_audit_package", return_value=static), \
                patch.object(BackendSkillBridge, "run_report_audit", return_value=browser), \
                patch("agent.react_tool_agent.replay_archive", return_value=""):
            for name in ("audit_backend_package", "build_release_zip"):
                receipt = json.loads(registry.execute(name, {"package_dir": str(self.package)}))
                self.assertEqual(receipt["audit_warning_count"], 11)
                self.assertEqual(receipt["audit_warnings"], warnings[:8])
        self.assertTrue(receipt["ok"] and receipt["audit_passed"] and receipt["replay_passed"])
        answer = json.dumps({"release": receipt})
        self.assertGreater(len(answer), 2500)
        self.assertEqual(json.loads(_stage_excerpt("stage4_audit_release", answer))["release"], receipt)
        self.assertEqual(len(_stage_excerpt("stage4_audit_release", "x" * 5000)), 2500)

    def test_browser_failure_blocks_tool_and_release(self):
        from skills_runtime.backend_skill_bridge import BackendSkillBridge
        self.package.mkdir(parents=True, exist_ok=True)
        registry = build_default_registry(self.root)
        passed = dict(passed=True, returncode=0, stdout="ok", stderr="")
        failed = dict(passed=False, returncode=1, stdout="", stderr="Broken parameter toggle")
        with patch.object(BackendSkillBridge, "run_audit_package", return_value=passed), \
                patch.object(BackendSkillBridge, "run_report_audit", side_effect=lambda pkg: failed.copy()):
            audit = json.loads(registry.execute("audit_backend_package", {"package_dir": str(self.package)}))
            self.assertFalse(audit["passed"])
            self.assertIn("toggle", audit["stderr"])
            release = json.loads(registry.execute("build_release_zip", {"package_dir": str(self.package)}))
            self.assertFalse(release["ok"])
            self.assertIn("toggle", release["audit_stderr"])
            self.assertFalse((self.case / "release").exists())

    def test_manual_draft_does_not_extend_a_finished_plot_window(self):
        from agent.react_tool_agent import repair_snapshot
        source = self.work / "prepare.py"
        source.write_text("first")
        self.assertIn("_work/prepare.py", repair_snapshot(self.case, "stage2_reconstruction"))
        folder = self.package / "example_output"
        folder.mkdir(parents=True)
        preview = folder / "preview.png"
        preview.write_bytes(b"first plot")
        baseline = repair_snapshot(self.case, "stage2_reconstruction")
        (self.work / "write_reports.py").write_text("new")
        self.assertEqual(baseline, repair_snapshot(self.case, "stage2_reconstruction"))
        self.assertIn("_work/write_reports.py", repair_snapshot(self.case, "stage3_manuals"))
        preview.write_bytes(b"new plot")
        self.assertNotEqual(baseline, repair_snapshot(self.case, "stage2_reconstruction"))

    def test_safe_planner_failure_classification(self):
        import requests
        from providers.openai_provider import APIError, request_failure
        for status, expected in [(401, ("HTTP 401", False)), (429, ("HTTP 429", False)),
                                 (503, ("HTTP 503", True)), (400, ("context_limit", False))]:
            response = requests.Response()
            response.status_code = status
            response._content = b"context_length_exceeded HTTP 502 timeout private text"
            error = APIError(response.text)
            error.__context__ = requests.HTTPError(response=response)
            self.assertEqual(request_failure(error), expected)
        self.assertEqual(request_failure(APIError("HTTP 502 context length")), ("APIError", False))
        self.assertEqual(request_failure(requests.exceptions.SSLError()), ("tls_error", False))
        self.assertEqual(request_failure(requests.exceptions.ChunkedEncodingError()),
                         ("interrupted_response", True))
        self.assertEqual(request_failure(requests.exceptions.JSONDecodeError("bad", "", 0)),
                         ("invalid_json_response", True))

    @patch("agent.react_tool_agent.time.sleep")
    def test_transient_recovery_keeps_messages_and_is_bounded(self, sleep):
        from agent.step_budget import StepBudget
        from providers.openai_provider import APIError, QuotaExhausted
        import requests
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        agent._budget = StepBudget()
        agent._budget.start_stage("stage2_reconstruction")
        failure = APIError("private text")
        failure.__cause__ = requests.Timeout("private url")
        call = agent.provider.chat_with_tools
        call.side_effect = [failure, {"content": "done"}, failure, QuotaExhausted()]
        self.assertEqual(agent._request_plan(messages=agent.messages), {"content": "done"})
        self.assertEqual(call.call_args_list[0], call.call_args_list[1])
        with self.assertRaises(APIError):
            agent._request_plan(messages=agent.messages)
        agent._budget.start_stage("stage3_manuals")
        with self.assertRaises(QuotaExhausted):
            agent._request_plan(messages=agent.messages)
        sleep.assert_called_once_with(12)
        self.assertEqual(call.call_count, 4)
        self.assertNotIn("private", json.dumps(agent._budget.events))
        self.assertEqual(agent._budget.events[0]["reason"], "request_timeout")

    def test_planner_defers_release_before_reports(self):
        from agent.step_budget import StepBudget
        agent = ReActToolAgent(project_root=self.root, provider=Mock())
        def names():
            return {item["function"]["name"] for item in agent._planner_tools()}
        original = names()
        self.assertIn("build_release_zip", original)
        agent._budget = StepBudget()
        for stage in ("stage1_discovery", "stage2_reconstruction"):
            agent._budget.start_stage(stage)
            self.assertFalse(names() & {"build_release_zip", "audit_backend_package", "render_bilingual_reports"})
            self.assertIn("visual_critique_figures", names())
            self.assertEqual("compare_label_layouts" in names(), stage == "stage2_reconstruction")
            self.assertEqual("probe_plot_parameters" in names(), stage == "stage2_reconstruction")
            self.assertEqual("configure_membership_chords" in names(), stage == "stage2_reconstruction")
            self.assertEqual("randomize_membership_patterns" in names(), stage == "stage2_reconstruction")
        plot_only = {"compare_label_layouts", "probe_plot_parameters",
                     "configure_membership_chords", "randomize_membership_patterns"}
        agent._budget.start_stage("stage3_manuals")
        self.assertEqual(names(), original - {"build_release_zip"} - plot_only)
        agent._budget.start_stage("stage4_audit_release")
        self.assertEqual(names(), original - plot_only)

    def test_manual_handoff_only_after_current_package_render(self):
        from agent.step_budget import StepBudget
        for current, passed, expected in [(True, True, 1), (False, True, 2), (True, False, 2)]:
            provider = Mock()
            registry = build_default_registry(self.root)
            registry.execute = Mock(return_value=json.dumps({
                "ok": True, "package_dir": str(self.package if current else self.root)}))
            provider.chat_with_tools.side_effect = [
                {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": "render",
                 "function": {"name": "render_bilingual_reports", "arguments": "{}"}}]},
                {"role": "assistant", "content": "done"}]
            agent = ReActToolAgent(project_root=self.root, provider=provider, registry=registry)
            agent._case = self.case
            agent._budget = StepBudget()
            agent._budget.start_stage("stage3_manuals")
            with patch("agent.react_tool_agent.stage_issue", return_value="" if passed else "stale"):
                self.assertEqual(agent.chat_turn("test", verbose=False)["steps_used"], expected)

    def test_repaired_release_stops_only_on_verified_final_tool(self):
        from agent.step_budget import StepBudget
        self.package.mkdir()
        contract = self.package / "backend_contract.json"
        contract.write_text(json.dumps({"parameters": [{}] * 90}))
        review = self.work / "visual_audit/round_2/critique_round_2.json"
        review.parent.mkdir(parents=True)
        review.write_text('{"round_index":2,"overall_score":93}')
        path = self.case / "release/test.zip"
        path.parent.mkdir()
        with zipfile.ZipFile(path, "w") as archive:
            archive.write(contract, "test/backend_contract.json")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix(".zip.sha256").write_text(f"{digest}  test.zip\n")
        for tail, checksum, expected in [([], digest, 1), ([], "stale", 2), (["write_job_file"], digest, 2)]:
            provider = Mock()
            registry = build_default_registry(self.root)
            registry.execute = Mock(return_value=json.dumps(dict(ok=True, audit_passed=True, replay_passed=True,
                                                                  zip_path=str(path), sha256=checksum)))
            provider.chat_with_tools.side_effect = [
                {"role": "assistant", "content": None, "tool_calls": [
                    {"type": "function", "id": name, "function": {"name": name, "arguments": "{}"}}
                    for name in ["build_release_zip", *tail]]},
                {"role": "assistant", "content": "second turn"}]
            agent = ReActToolAgent(project_root=self.root, provider=provider, registry=registry)
            agent._case = self.case
            agent._budget = StepBudget()
            agent._budget.start_stage("stage4_audit_release")
            result = agent.chat_turn("test", verbose=False)
            self.assertEqual(result["steps_used"], expected)
            self.assertEqual(provider.chat_with_tools.call_count, expected)
            self.assertEqual(len(agent.trace), 1)
            if expected == 1:
                self.assertEqual(json.loads(result["final_answer"])["visual_round"], 2)

    def test_clean_handoff_needs_no_planner_call(self):
        self.package.mkdir()
        contract = self.package / "backend_contract.json"
        contract.write_text(json.dumps({"parameters": [{}] * 90,
            "package_identity": {"status": "APPROXIMATE_PUBLIC_RECONSTRUCTION"}}))
        review = self.work / "visual_audit/round_1/critique_round_1.json"
        review.parent.mkdir(parents=True)
        review.write_text('{"round_index":1,"overall_score":92}')
        path = self.case / "release/test.zip"
        path.parent.mkdir()
        with zipfile.ZipFile(path, "w") as archive:
            archive.write(contract, "test/backend_contract.json")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix(".zip.sha256").write_text(f"{digest}  test.zip\n")
        registry = Mock()
        registry.execute.return_value = json.dumps(dict(ok=True, audit_passed=True, replay_passed=True,
                                                       zip_path=str(path), sha256=digest))
        agent = ReActToolAgent(project_root=self.root, provider=Mock(), registry=registry)
        with patch("agent.react_tool_agent.stage_issue", wraps=stage_issue) as gate:
            gate.side_effect = lambda stage, *args: stage_issue(stage, *args) if stage.startswith("stage4") else ""
            agent.chat_turn = Mock(return_value={"status":"completed","steps_used":1,"final_answer":"done"})
            result = agent.run_staged_reproduction("title", "Figure 3", "test", verbose=False)
        self.assertEqual(result["overall_status"], "COMPLETED")
        self.assertEqual(agent.chat_turn.call_count, 3)
        final = result["stages"]["stage4_audit_release"]
        self.assertEqual(final["steps_used"], 0)
        self.assertIn("APPROXIMATE_PUBLIC_RECONSTRUCTION", final["answer_excerpt"])
        contract.write_text("{}")
        self.assertIn("changed", agent._try_release(self.case)[1])

    def test_report_table_returns_all_default_and_translation_issues_at_once(self):
        from bs4 import BeautifulSoup
        from tools.reference_outline import parameter_table_issues
        contract = self.work / "contract.json"
        contract.write_text(json.dumps({"parameters": [
            {"name": name, "default": value, "meaning": "Text", "meaning_cn": "文字"}
            for name, value in (("tag", ""), ("label", "A\nB"), ("size", 1), ("show", True))
        ]}))
        section = BeautifulSoup("<pre></pre>", "html.parser")
        rows = [["tag", "", "文字"], ["label", r"A\nB", "Text"], ["size", "1.0", "文字"]]
        section.pre["data-parameter-rows"] = json.dumps(rows)
        issues = parameter_table_issues(section, contract, "cn")
        self.assertEqual(len(issues), 3)
        self.assertIn("missing: show", issues[0])
        self.assertIn("label, tag", issues[1])
        self.assertIn("wrong meaning_cn: label", issues[2])
        rows[0][1] = '""'
        rows[1] = ["label", "A\nB", "文字"]
        rows.append(["show", "TRUE", "文字"])
        section.pre["data-parameter-rows"] = json.dumps(rows)
        self.assertFalse(parameter_table_issues(section, contract, "cn"))

    def test_manual_reference_reports_heading_and_nesting_drift_together(self):
        from bs4 import BeautifulSoup
        from tools.reference_outline import outline_issues
        doc = BeautifulSoup('<section><h1>Notebook</h1><div class="section level2"><h2>test</h2></div></section>'
                            '<section><h1>Unrelated</h1></section>', 'html.parser')
        outline = {"chapter_titles": {"en": ["1 Rmd", "2 Run main.R"]},
                   "chapters_with_subsections": {"en": [2]}}
        issues = outline_issues(doc.select("section"), outline, "en", True)
        self.assertEqual(len(issues), 2)
        self.assertIn("Run main.py", issues[0])
        self.assertIn("found [1]", issues[1])
        doc.select("h1")[1].string = "2 Run main.py"
        doc.select("section")[1].append(doc.div.extract())
        self.assertFalse(outline_issues(doc.select("section"), outline, "en", True))

    def test_manual_reference_outline_stays_with_designated_archive(self):
        import zipfile
        from tools.reference_outline import reference_outline
        style = self.root / "style.zip"
        with zipfile.ZipFile(style, "w") as z:
            z.writestr("ref/report_style.css", "body {}")
            z.writestr("ref/example_input/scores.tsv", "never_forward")
            for lang in ("cn", "en"):
                text = ""
                for i in range(1, 15):
                    inner = '<div class="section level2"><h2>private_heading</h2></div>' if i in (4, 7) else ""
                    text += f'<div class="section level1"><h1>{i} Chapter</h1>{inner}<p>hidden_body</p></div>'
                z.writestr(f"ref/manual_{lang}.html", text)
        expected = reference_outline(str(style))
        self.assertEqual(expected["chapters_with_subsections"]["cn"], [4, 7])
        self.assertEqual(len(expected["chapter_titles"]["en"]), 14)
        for token in ("private_heading", "hidden_body", "never_forward"):
            self.assertNotIn(token, str(expected))
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        registry.reference_package = str(style)
        result = json.loads(registry.execute("inspect_workbook", {"file_path": "style.zip"}))
        self.assertEqual(result["manual_reference"], expected)
        denied = json.loads(registry.execute("inspect_workbook", {"file_path": "other/style.zip"}))
        self.assertNotIn("manual_reference", denied)
        self.assertIn("get_skill_guidance", denied["error"])
        self.assertFalse(denied["ok"])
        style.write_bytes(b"invalid")
        self.assertEqual(reference_outline(str(style)), {})

    def test_public_names_are_independent_of_internal_layout_terms(self):
        from tools.reference_outline import compact_names
        from agent.react_tool_agent import _derive_canonical_package_name, manual_contract_notes
        for name in ("signed_membership_chord", "Circos", "signedOverlapChords", "circlize", "chord_diagram"):
            self.assertEqual(compact_names(name), ("circos", "Circos"))
        self.assertEqual(compact_names("upset_chord"), ("upset_chord", "UpsetChord"))
        self.assertEqual(compact_names("mirror_violin"), ("mirror_violin", "MirrorViolin"))
        self.assertEqual(compact_names("wnt_enrichment"), ("wnt_enrichment", "WNTEnrichment"))
        self.package.mkdir(parents=True, exist_ok=True)
        identity = {"paper": "A study, Nature (2023)", "plot_family": "signed_membership_chord",
                    "manual_stem": "Circos", "figure_panel": "Extended Data Figure 11g", "language": "R"}
        (self.package / "backend_contract.json").write_text(json.dumps({"package_identity": identity}))
        self.assertEqual(_derive_canonical_package_name(self.package, "other"), "circos_2023_Nature_EDFig11g_R")
        self.assertFalse(manual_contract_notes(self.package, ["Circos_cn.html", "Circos_en.Rmd"]))
        self.assertIn("Circos_cn", manual_contract_notes(self.package, ["signed_membership_chord_cn.html"]))

    def test_zip_token_single_prefix_preserves_published_panel_case(self):
        from agent.react_tool_agent import _derive_canonical_package_name
        from tools.repo_scanner import figure_filename_token
        self.package.mkdir(parents=True, exist_ok=True)
        identity = dict(journal="Cell", year=2024, plot_family="density", language="R")
        for raw, expected in (("EDFig8b", "EDFig8b"), ("ED Fig. 8B", "EDFig8B"),
                              ("Supplementary Figure 4E", "FigS4E"), ("Fig.S4E", "FigS4E"),
                              ("S4E", "FigS4E"), ("Figure 2 H", "Fig2H"), ("11g", "Fig11g")):
            with self.subTest(raw=raw):
                identity["figure_panel"] = raw
                (self.package / "backend_contract.json").write_text(json.dumps({"package_identity": identity}))
                self.assertEqual(_derive_canonical_package_name(self.package, "other"),
                                 f"density_2024_Cell_{expected}_R")
        self.assertFalse(figure_filename_token("Figure 7a-c"))

    def test_release_name_uses_citation_only_for_the_same_doi(self):
        from agent.react_tool_agent import _derive_canonical_package_name
        self.package.mkdir(parents=True, exist_ok=True)
        identity = {"doi": "10.123/example", "paper": "A cell atlas of muscle",
                    "figure_panel": "Extended Data Fig. 6d", "plot_family": "density", "language": "R"}
        contract = self.package / "backend_contract.json"
        contract.write_text(json.dumps({"package_identity": identity}))
        citation = ("10.123/EXAMPLE", "A cell atlas, Nature Genetics (2025)")
        def name():
            return _derive_canonical_package_name(self.package, "fallback", citation)
        self.assertEqual(name(), "density_2025_NatGenet_EDFig6d_R")
        identity["doi"] = "10.123/other"
        contract.write_text(json.dumps({"package_identity": identity}))
        self.assertEqual(name(), "fallback")
        identity.update(journal="Nature Microbiology", year=2024)
        contract.write_text(json.dumps({"package_identity": identity}))
        self.assertEqual(name(), "density_2024_NatureMicrobiology_EDFig6d_R")
        del identity["journal"]
        contract.write_text(json.dumps({"package_identity": identity}))
        self.assertEqual(name(), "fallback")
        identity.update(journal="Nature", language="")
        contract.write_text(json.dumps({"package_identity": identity}))
        self.assertEqual(name(), "fallback")

    def test_release_failure_routes_specific_feedback_to_repair(self):
        registry = Mock()
        registry.execute.return_value = '{"ok":false,"error":"browser overflow"}'
        agent = ReActToolAgent(project_root=self.root, provider=Mock(), registry=registry)
        agent.chat_turn = Mock(side_effect=[{"status":"completed","steps_used":1,"final_answer":"ok"}] * 3 +
                               [{"status":"completed","steps_used":1,"final_answer":"STATUS: BLOCKED"}])
        with patch("agent.react_tool_agent.stage_issue", return_value=""):
            result = agent.run_staged_reproduction("title", "Figure 3", "test", verbose=False)
        self.assertIn("browser overflow", agent.chat_turn.call_args.args[0])
        self.assertEqual(result["overall_status"], "BLOCKED")

    def test_release_requires_current_receipt(self):
        stage = "stage4_audit_release"
        self.assertTrue(stage_issue(stage, self.case, {}))
        path = self.case / "release/test.zip"
        path.parent.mkdir()
        self.package.mkdir()
        source = self.package / "main.py"
        source.write_text("print(1)")
        with zipfile.ZipFile(path, "w") as z:
            z.write(source, "test/main.py")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix(".zip.sha256").write_text(f"{digest}  test.zip\n")
        receipt = dict(ok=True, audit_passed=True, replay_passed=True, zip_path=str(path), sha256=digest)
        result = {"trace": [{"calls": [{"tool": "build_release_zip", "receipt": receipt}]}]}
        self.assertFalse(stage_issue(stage, self.case, result))
        duplicate = path.with_name("old.zip")
        duplicate.write_bytes(path.read_bytes())
        self.assertIn("single current release", stage_issue(stage, self.case, result))
        duplicate.unlink()
        source.write_text("print(2)")
        self.assertTrue(stage_issue(stage, self.case, result))
        path.write_bytes(b"changed")
        self.assertTrue(stage_issue(stage, self.case, result))

    def test_clean_zip_replay(self):
        buf = io.BytesIO()
        Image.new("RGB", (5, 5), "red").save(buf, format="PNG")
        path = self.work / "example.zip"
        registry = build_default_registry(self.root)
        def execute(script, **kwargs):
            return json.loads(registry.execute("run_job_script", {"script_path": script, **kwargs}))
        for bad in (False, True):
            with zipfile.ZipFile(path, "w") as z:
                for entry in ["main", "plot"]:
                    code = ("from pathlib import Path\np=Path('example_output')\nassert not list(p.iterdir())\n"
                            f"(p/'preview.png').write_bytes({buf.getvalue()!r})\n"
                            "(p/'preview.pdf').write_bytes(b'%PDF-1.4')\n")
                    z.writestr(f"demo/{entry}.py", "" if bad and entry == "plot" else code)
                z.writestr("demo/example_output/preview.png", buf.getvalue())
                z.writestr("demo/example_output/preview.pdf", b"%PDF-1.4")
            self.assertEqual(bool(replay_archive(path, execute)), bad)
