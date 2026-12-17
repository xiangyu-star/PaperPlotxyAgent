import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from agent.react_tool_agent import ReActToolAgent, build_default_registry
from agent.step_budget import StepBudget
from providers.llm_provider import APIError, QuotaExhausted
from providers.openai_provider import OpenAIProvider
from tools.planner_view import checkpoint_overviews, downloaded_overview, prepare_source_panel, preview_message, unique_overview
from tools.planner_view import detail_checkpoint, resume_detail, review_detail
from tools.visual_candidates import archive_candidate


def reply(status=200, text=""):
    result = Mock(status_code=status, text=text, headers={"Retry-After": "2"})
    result.json.return_value = {
        "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
        "choices": [{"message": {"role": "assistant", "content": "ok"}}],
        "usage": {"total_tokens": 12},
    }
    return result


class PlannerViewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name) / "job"
        (self.case / "_work").mkdir(parents=True)
        self.gen = self.case / "package/example_output/preview.png"
        self.ref = self.case / "package/figure_ref/original_figure.png"
        for f, color in [(self.gen, "red"), (self.ref, "blue")]:
            f.parent.mkdir(parents=True)
            Image.new("RGB", (96, 60), color).save(f)
        self.agent = ReActToolAgent(provider=OpenAIProvider(
            api_key="fixture", model="gpt-5", reasoning_effort="high"), registry=Mock())
        self.agent._case = self.case
        self.agent._budget = StepBudget(stage="stage2_reconstruction")
        self.messages = [{"role": "user", "content": "draw"}]

    def plan(self, choice="auto"):
        return self.agent._request_plan(messages=self.messages, tool_choice=choice,
                                        tools=[{"type": "function", "function": {"name": "draw"}}])

    def blocked_detail(self):
        package = self.case / "package"
        (package / "example_input").mkdir()
        for name in ("example_input/file.tsv", "main.R", "plot.R", "backend_contract.json"):
            (package / name).write_text(name)
        pdf = self.gen.with_suffix(".pdf")
        pdf.write_bytes(b"test pdf")
        files = {p.relative_to(package).as_posix(): sha256(p.read_bytes()).hexdigest()
                 for p in (self.gen, self.ref, pdf)}
        review = {"ok": True, "round_index": 1, "reference_extent": "complete",
                  "verdict": "NEEDS_REFINEMENT", "reviewed_files": files, "artifacts": {},
                  "blocking_defects": [{"category": "labels_and_typography"}]}
        folder = self.case / "_work/visual_audit/round_1"
        folder.mkdir(parents=True)
        review.update(archive_candidate(package, folder, review))
        for name in ("perimeter_grid", "text_collision_grid", "hotspot_grid"):
            path = folder / (name + ".png")
            Image.new("RGB", (512, 280), "green").save(path)
            review["artifacts"][name] = str(path)
        return review

    def test_review_detail_depends_on_every_root_renderer(self):
        helper = self.case / "package/drawing.R"
        helper.write_text("initial")
        review = self.blocked_detail()
        detail = review_detail(self.case, review)
        self.assertTrue(detail.current())
        helper.write_text("new")
        self.assertFalse(detail.current())
        helper.write_text("initial")
        self.assertTrue(detail.current())
        helper.with_name("extra.R").write_text("new")
        self.assertFalse(detail.current())
        saved = self.case / "_work/visual_audit/round_1/candidate/snapshot.json"
        row = json.loads(saved.read_bytes())
        row["files"]["../escape.R"] = row["files"].pop("drawing.R")
        saved.write_text(json.dumps(row))
        self.assertIsNone(review_detail(self.case, review))

    @patch("providers.openai_provider.requests.post")
    def test_requested_review_windows_are_current_bound_and_sent_as_one_image(self, post):
        post.return_value = reply()
        root = self.case.parent.resolve()
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        case = root / "jobs/demo"
        case.parent.mkdir()
        self.case.rename(case)
        self.gen, self.ref = [case / p.relative_to(self.case) for p in (self.gen, self.ref)]
        self.case = self.agent._case = case
        reg = self.agent.registry = build_default_registry(root, provider=self.agent.provider)
        reg.active_work = case / "_work"
        review = self.blocked_detail()
        folder = reg.active_work / "visual_audit/round_1"
        crops = [folder / f"hotspot_H{i}.png" for i in range(1, 5)]
        for p, color in zip(crops, ("red", "green", "blue", "yellow")):
            Image.new("RGB", (928, 494), color).save(p)
        review["artifacts"]["hotspot_crops"] = list(map(str, crops))
        read = lambda p: json.loads(reg.execute("read_local_file", {"file_path": str(p)}))
        self.assertFalse(read(crops[0])["ok"])
        self.agent._remember_review(review)
        self.assertTrue(read(crops[1])["diagnostic_only"])
        self.assertTrue(read(crops[1])["ok"])
        answer = read(crops[3])
        self.assertEqual(answer["windows"], ["hotspot_H2.png", "hotspot_H4.png"])
        self.assertEqual(answer["region"], [0, 0, 928, 988])
        with Image.open(BytesIO(reg.measurement_preview[0].getvalue())) as sheet:
            self.assertGreater(sheet.getpixel((40, 100))[1], 115)
            self.assertGreater(sheet.getpixel((40, 600))[0], 240)
        self.assertFalse(read(self.ref)["ok"])
        self.plan()
        self.assertEqual(str(post.call_args.kwargs["json"]).count("data:image/jpeg"), 1)
        self.assertIsNone(reg.measurement_preview)
        self.assertEqual(self.agent._budget.events[-1]["event"], "review_windows")
        self.assertFalse(reg.image_downloads or reg.resume_images)

        self.assertTrue(read(self.ref)["ok"])
        self.assertFalse(read(crops[0])["ok"])
        self.assertEqual(reg.measurement_preview[1]["case_image"], "reference_crop")
        reg.measurement_preview = None
        self.assertTrue(read(crops[0])["ok"])
        Image.new("RGB", (928, 494), "white").save(crops[0])
        self.assertFalse(read(crops[0])["ok"])
        self.plan()
        self.assertNotEqual(self.agent._budget.events[-1]["event"], "review_windows")
        self.assertTrue(read(crops[2])["ok"])
        (case / "package/example_input/file.tsv").write_text("edited")
        self.assertFalse(read(crops[3])["ok"])
        self.plan()
        self.assertIsNone(reg.measurement_preview)
        self.assertNotIn("data:image/jpeg", str(post.call_args.kwargs["json"]))
        self.agent._remember_review({**review, "verdict": "PASS"})
        self.assertIsNone(reg.review_windows)
        self.assertFalse(read(crops[1])["ok"])

    def test_interrupted_repair_keeps_a_bound_detail_and_no_user_text_or_approval(self):
        row = self.blocked_detail()
        row["summary_zh"] = "private-review"
        folder = self.case / "_work/visual_audit/round_1"
        path = folder / "critique_round_1.json"
        path.write_text(json.dumps(row))
        self.agent._remember_review({**row, "layout_proofs": {"options": [
            {"changes": {"untrusted": "private-text"}}, {"changes": {"item_pt": 5.2}}]}})
        record = self.agent._repair_checkpoint
        self.assertEqual(set(record), {"round", "fingerprint", "changes"})
        self.assertEqual(record["changes"], {"item_pt": 5.2})
        self.assertNotIn("private-", json.dumps(record))
        detail, check = resume_detail(self.case, record)
        self.assertEqual(check, row)
        self.assertEqual(detail, self.agent._pending_detail)
        for change in ({"round": False}, {"fingerprint": "0" * 64}, {"changes": {"item_pt": 2.5}}):
            self.assertIsNone(resume_detail(self.case, {**record, **change}))
        for f in [path, folder / "candidate/snapshot.json", self.ref, self.gen, self.gen.with_suffix(".pdf"),
                  *(self.case / "package" / n for n in ("main.R", "plot.R", "backend_contract.json",
                                                       "example_input/file.tsv"))]:
            with self.subTest(file=f.name):
                old = f.read_bytes()
                f.write_bytes(old + b" ")
                self.assertIsNone(resume_detail(self.case, record))
                f.write_bytes(old)
        self.assertIsNotNone(resume_detail(self.case, record))
        grid = Path(row["artifacts"]["perimeter_grid"])
        old = grid.read_bytes()
        Image.new("RGB", (512, 280), "yellow").save(grid)
        self.assertIsNone(resume_detail(self.case, record))
        grid.write_bytes(old)
        newer = folder.parent / "round_2/critique_round_2.json"
        newer.parent.mkdir()
        newer.write_text("{}")
        self.assertIsNone(resume_detail(self.case, record))
        self.agent._remember_review({**row, "verdict": "PASS", "blocking_defects": []})
        self.assertEqual(self.agent._repair_checkpoint, {})
        self.assertFalse(detail_checkpoint(None, 1))

    def test_blocked_pair_shows_original_detail_once_on_a_normal_planning_call(self):
        review = self.blocked_detail()
        self.agent._pending_detail = review_detail(self.case, review)
        self.assertEqual(self.agent._pending_detail.kind, "perimeter_grid")
        Image.new("RGB", (80, 80), "red").save(review["artifacts"]["perimeter_grid"])
        with patch.object(self.agent.provider, "chat_with_tools") as plan:
            self.plan()
            self.assertIn("刚生成", str(plan.call_args.kwargs["planner_preview"]))
            self.plan("none")
            self.assertNotIn("planner_preview", plan.call_args.kwargs)
            self.plan()
            parts = plan.call_args.kwargs["planner_preview"]["content"]
            self.assertIn("本稿评审局部", parts[0]["text"])
            with Image.open(BytesIO(base64.b64decode(parts[1]["image_url"].split(",")[1]))) as im:
                self.assertEqual(im.size, (512, 280))
                self.assertGreater(im.getpixel((12, 14))[1], 108)
            self.agent._pending_detail = review_detail(self.case, review)
            self.plan()
            self.assertNotIn("planner_preview", plan.call_args.kwargs)
        self.assertEqual(len(self.agent._shown_details), 1)
        self.assertEqual(len(self.agent._shown_pairs), 1)
        self.assertEqual(self.agent._budget.events[-1]["event"], "review_detail_perimeter_grid")
        self.assertNotIn("base64,", repr(self.agent._budget.events))

    def test_detail_never_inherits_an_old_job_or_unverified_artifact(self):
        review = self.blocked_detail()
        for patch0 in ({"ok": False}, {"reused_review": True}, {"blocking_defects": []},
                       {"verdict": "PASS"}, {"reference_extent": "uncertain"}, {"round_index": 9},
                       {"artifacts": {"perimeter_grid": str(self.ref)}},
                       {"reviewed_files": {**review["reviewed_files"], "example_output/preview.pdf": "other"}}):
            self.assertIsNone(review_detail(self.case, {**review, **patch0}))
        grid = review_detail(self.case, review)
        shown, used = set(), set()
        self.assertIsNone(grid.message(self.case, shown, used, responses=False))
        preview_message(self.case, shown, responses=False)
        self.assertIsNone(grid.message(self.case.parent, shown, used, responses=False))
        self.assertIsNone(grid.message(self.case, shown, {1, 2, 3}, responses=False))
        for name in ("main.R", "plot.R", "backend_contract.json", "example_input/file.tsv",
                     "example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"):
            path = self.case / "package" / name
            original = path.read_bytes()
            path.write_bytes(original + b"changed")
            self.assertIsNone(grid.message(self.case, shown, used, responses=False))
            path.write_bytes(original)
        self.assertFalse(used)
        self.assertEqual(grid.message(self.case, shown, used, responses=False)["content"][1]["type"], "image_url")
        del review["artifacts"]["perimeter_grid"]
        self.assertEqual(review_detail(self.case, review).kind, "text_collision_grid")
        review["blocking_defects"] = [{"category": "color_palette_and_opacity"}]
        self.assertEqual(review_detail(self.case, review).kind, "hotspot_grid")
        review["blocking_defects"] = [{"category": "reference_extent"}]
        self.assertIsNone(review_detail(self.case, review))

    def test_trial_preview_is_one_shot_and_never_uses_active_pair_quota(self):
        preview = self.case / "_work/membership_trial/package/example_output/preview.png"
        preview.parent.mkdir(parents=True)
        self.gen.replace(preview)
        self.agent._trial_pending = True
        with patch.object(self.agent.provider, "chat_with_tools") as plan:
            self.plan()
            self.assertIn("临时试排", str(plan.call_args.kwargs["planner_preview"]))
            self.assertEqual(len(self.agent._shown_trials), 1)
            self.assertFalse(self.agent._shown_pairs)
            self.assertFalse(self.agent._trial_pending)
            self.assertEqual(self.agent._budget.events[-1]["event"], "trial_preview_attempt")
            self.plan()
            self.assertNotIn("临时试排", str(plan.call_args.kwargs.get("planner_preview")))
            self.gen.write_bytes(preview.read_bytes())
            self.plan()
            self.assertIn("刚生成", str(plan.call_args.kwargs["planner_preview"]))
            self.assertEqual(len(self.agent._shown_pairs), 1)
        self.assertFalse((self.case / "_work/visual_audit").exists())

    def test_downloaded_overview_requires_matching_job_path_and_bytes(self):
        folder = (self.case / "_work").resolve()
        sample = folder / "source.png"
        metadata = PngInfo()
        metadata.add_text("Comment", "must not be forwarded")
        Image.new("RGB", (2100, 1700), "white").save(sample, pnginfo=metadata)
        downloads = {sample: sha256(sample.read_bytes()).hexdigest()}
        buffer, info = downloaded_overview(folder, sample, downloads)
        self.assertEqual(info["region"], [0, 0, 2100, 1700])
        self.assertNotIn(b"must not be forwarded", buffer.getvalue())
        self.assertTrue(info["overview_only"])
        self.assertNotIn("ring_geometry", info)
        with self.assertRaises(ValueError):
            downloaded_overview(folder, sample, {})
        with self.assertRaises(ValueError):
            downloaded_overview(folder, self.ref, {self.ref: sha256(self.ref.read_bytes()).hexdigest()})
        Image.new("RGB", (100, 100), "blue").save(sample)
        with self.assertRaises(ValueError):
            downloaded_overview(folder, sample, downloads)

    def test_auto_overview_never_selects_between_different_illustrations(self):
        folder = (self.case / "_work").resolve()
        first, second = folder / "a.png", folder / "b.png"
        self.ref.unlink()
        Image.new("RGB", (220, 190), "red").save(first)
        Image.new("RGB", (110, 95), "red").save(second)
        downloads = {first: sha256(first.read_bytes()).hexdigest()}
        self.assertEqual(unique_overview(folder, downloads, None)[1]["source"], "a.png")
        downloads[second] = sha256(second.read_bytes()).hexdigest()
        self.assertIsNone(unique_overview(folder, downloads, []))
        self.assertIsNone(unique_overview(folder, downloads, {"larger": "a.png"}))
        pair = [{"larger": "a.png", "smaller": "b.png"}]
        self.assertEqual(unique_overview(folder, downloads, pair)[1]["region"], [0, 0, 220, 190])
        self.ref.write_bytes(first.read_bytes())
        self.assertIsNone(unique_overview(folder, downloads, pair))

    def test_resume_overviews_are_relative_bounded_and_checked_on_use(self):
        work = (self.case / "_work").resolve()
        source = work / "a.png"
        Image.new("RGB", (54, 54), "green").save(source)
        digest = sha256(source.read_bytes()).hexdigest()
        saved = {s: digest for s in ("../a.png", "/a.png", "C:/a.png", r"b\a.png", "a.pdf",
                                     "./a.png", "b//a.png", "a.png")}
        saved["bad.png"] = "not a digest"
        restored = checkpoint_overviews(work, saved)
        self.assertEqual(restored, {source: digest})
        self.assertTrue(downloaded_overview(work, source, restored)[1]["overview_only"])
        source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            downloaded_overview(work, source, restored)
        self.assertFalse(checkpoint_overviews(work, []))
        self.assertFalse(checkpoint_overviews(work, {str(i)+".jpg": digest for i in range(13)}))

    @patch("providers.openai_provider.requests.post")
    def test_active_drawing_can_be_reinspected_without_becoming_author_data(self, post):
        post.return_value = reply()
        root = self.case.parent.resolve()
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        reg = self.agent.registry = build_default_registry(root, provider=self.agent.provider)
        case = root / "jobs/job"
        reg.active_work = case/"_work"
        reg.active_work.mkdir(parents=True)
        self.agent._case = case
        for role, rel in [("reference_crop", "figure_ref/original_figure.png"),
                          ("generated_preview", "example_output/preview.png")]:
            path = case/"package"/rel
            path.parent.mkdir(parents=True)
            Image.new("RGB", (120, 80), "blue").save(path)
            read = lambda p: json.loads(reg.execute("read_local_file", {"file_path": str(p)}))
            self.assertFalse(read(self.ref)["ok"])
            result = read(path)
            self.assertTrue(result["diagnostic_only"])
            self.assertEqual(result["case_image"], role)
            self.assertFalse(read(path)["ok"])
            self.plan()
            self.assertIsNone(reg.measurement_preview)
            self.assertIn("data:image/jpeg", str(post.call_args.kwargs["json"]))
            self.assertEqual(self.agent._budget.events[-1]["event"], role)
            self.assertFalse(reg.image_downloads or reg.resume_images)
            self.assertFalse((reg.active_work/"visual_audit").exists())

    @patch("providers.openai_provider.requests.post")
    def test_measurement_does_not_replace_pending_overview_or_queue_if_disabled(self, post):
        post.return_value = reply()
        root = self.case.parent.resolve()
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        work = (self.case / "_work").resolve()
        photo = work / "a.png"
        detail = work / "b.png"
        Image.new("RGB", (180, 130), "red").save(photo)
        Image.new("RGB", (150, 140), "blue").save(detail)
        reg = self.agent.registry = build_default_registry(root, provider=self.agent.provider)
        reg.active_work = work
        reg.allow_published_geometry = True
        read = lambda: json.loads(reg.execute("read_local_file", {"file_path": str(photo)}))
        measure = lambda: json.loads(reg.execute("measure_published_panel", {"file_path": str(detail)}))
        self.assertIn("resume", read()["next_action"])
        reg.image_downloads[photo] = sha256(photo.read_bytes()).hexdigest()
        self.assertTrue(read()["ok"])
        pending = reg.measurement_preview
        self.assertIn("remains queued", measure()["preview_note"])
        self.assertIs(reg.measurement_preview, pending)
        self.agent.provider.start_usage_window()
        self.agent.provider.usage["preview_disabled"] = True
        self.plan()
        self.assertIsNone(reg.measurement_preview)
        self.assertNotIn("data:image", str(post.call_args.kwargs["json"]))
        self.assertIn("cannot accept images", read()["error"])
        self.assertIn("cannot accept images", measure()["preview_note"])
        self.assertIsNone(reg.measurement_preview)

    @patch("providers.openai_provider.requests.post")
    def test_explicit_user_input_only_once_in_discovery(self, post):
        post.return_value = reply()
        self.agent._budget.stage = "stage1_discovery"
        panel = prepare_source_panel(self.case / "_work", str(self.ref))
        self.agent._source_panel = panel
        self.plan()
        self.assertIn("data:image/jpeg", str(post.call_args.kwargs["json"]))
        self.plan()
        self.assertNotIn("data:image/jpeg", str(post.call_args.kwargs["json"]))
        self.assertFalse(self.agent._shown_pairs)
        self.assertEqual(self.agent._budget.events[0]["event"], "source_panel_attempt")
        self.assertNotIn("base64", repr(self.agent.messages))
        self.assertEqual((self.case / "_work" / panel["filename"]).read_bytes(), self.ref.read_bytes())

    @patch("providers.openai_provider.requests.post")
    def test_both_protocols_current_pair_only(self, post):
        post.return_value = reply()
        for model, key in [("gpt-5", "input"), ("gpt-4o", "messages")]:
            self.agent.provider.model = model
            self.agent._shown_pairs.clear()
            self.plan()
            parts = post.call_args.kwargs["json"][key][-1]["content"]
            payload = parts[1]["image_url"]
            if key == "messages":
                self.assertEqual(parts[1]["type"], "image_url")
                payload = payload["url"]
            else:
                self.assertEqual(parts[1]["type"], "input_image")
            with Image.open(BytesIO(base64.b64decode(payload.split(",")[1]))) as im:
                self.assertEqual(im.size, (1292, 830))
                self.assertGreater(im.getpixel((320, 430))[0], 245)
                self.assertGreater(im.getpixel((970, 430))[2], 245)
            self.plan()
            self.assertEqual(post.call_args.kwargs["json"][key], self.messages)
            self.assertEqual(len(self.messages), 1)
            self.assertNotIn("base64,", repr(self.agent._budget.events))
            self.assertFalse(list((self.case / "_work").iterdir()))
        self.assertEqual(self.agent.provider.usage["planner_previews"], 2)

    @patch("providers.openai_provider.requests.post")
    def test_only_during_plotting_and_not_summary(self, post):
        post.return_value = reply()
        self.plan("none")
        for stage in ["stage1_discovery", "stage3_manuals", "stage4_release"]:
            self.agent._budget.stage = stage
            self.plan()
        self.assertEqual(len(self.agent._shown_pairs), 0)
        self.assertTrue(all(call.kwargs["json"]["input"] == self.messages for call in post.call_args_list))

    @patch("providers.openai_provider.time.sleep")
    @patch("providers.openai_provider.requests.post")
    def test_rate_limit_waits_then_degrades_only_preview(self, post, sleep):
        post.side_effect = [reply(429), reply(), reply()]
        self.plan()
        Image.new("RGB", (8, 6), "black").save(self.ref)
        self.plan()
        self.assertEqual([len(c.kwargs["json"]["input"]) for c in post.call_args_list], [2, 1, 2])
        self.assertGreaterEqual(sleep.call_args.args[0], 2)
        self.assertEqual(self.agent.provider.usage["preview_fallbacks"], 1)
        self.assertEqual(self.agent.provider.usage["planner_previews"], 1)
        self.assertEqual(self.agent.provider.usage["total"], 24)
        self.agent.provider.start_usage_window(100)
        self.assertNotIn("preview_fallbacks", self.agent.provider.usage)

    @patch("providers.openai_provider.requests.post")
    def test_rejected_image_and_billing(self, post):
        post.side_effect = [reply(415), reply(), reply()]
        self.plan()
        Image.new("RGB", (8, 6), "black").save(self.ref)
        self.plan()
        self.assertEqual([len(c.kwargs["json"]["input"]) for c in post.call_args_list], [2, 1, 1])
        self.assertTrue(self.agent.provider.usage["preview_disabled"])
        self.agent.provider.start_usage_window(100)
        self.agent._shown_pairs.clear()
        post.side_effect = [reply(429, "insufficient_quota")]
        with self.assertRaises(QuotaExhausted):
            self.plan()
        self.assertEqual(post.call_count, 4)
        self.assertNotIn("preview_fallbacks", self.agent.provider.usage)

    @patch("providers.openai_provider.requests.post")
    def test_payload_rejection_is_local_unless_image_modality_is_unsupported(self, post):
        for code, text, final_length in [(413, "too large", 2), (400, "input too long", 2),
                                         (422, "this model does not support image inputs", 1)]:
            with self.subTest(code=code):
                self.agent.provider.start_usage_window()
                self.agent._shown_pairs.clear()
                post.reset_mock()
                post.side_effect = [reply(code, text), reply(), reply()]
                self.plan()
                Image.new("RGB", (8, 6), (code % 256, 128, 0)).save(self.ref)
                self.plan()
                self.assertEqual([len(c.kwargs["json"]["input"]) for c in post.call_args_list],
                                 [2, 1, final_length])

    def test_changed_pair_limit_and_corrupt_input(self):
        seen = set()
        self.ref.write_bytes(b"invalid")
        self.assertIsNone(preview_message(self.case, seen, responses=True))
        for i in range(7):
            Image.new("RGB", (8, 8), (i, 0, 0)).save(self.ref)
            self.assertEqual(bool(preview_message(self.case, seen, responses=True)), i < 6)
        self.assertEqual(len(seen), 6)

    def record_review(self, number, verdict="NEEDS_REFINEMENT", **overrides):
        folder = self.case / "_work/visual_audit" / f"round_{number}"
        folder.mkdir(parents=True, exist_ok=True)
        report = folder / f"critique_round_{number}.json"
        files = {p.relative_to(self.case / "package").as_posix(): sha256(p.read_bytes()).hexdigest()
                 for p in (self.gen, self.ref)}
        data = {"ok": True, "verdict": verdict, "reviewed_files": files, **overrides}
        report.write_text(json.dumps(data), encoding="utf8")
        return report

    def test_distinct_reviewed_revisions_continue_after_six_pairs_but_have_a_ceiling(self):
        seen = set()
        for i in range(1, 18):
            Image.new("RGB", (96, 60), (11 * i, 30, 0)).save(self.gen)
            message = preview_message(self.case, seen, responses=True)
            self.assertEqual(bool(message), i <= 16, i)
            self.record_review(i)
            self.assertIsNone(preview_message(self.case, seen, responses=True))
        self.assertEqual(len(seen), 16)

    def test_late_preview_requires_fresh_local_review_and_a_genuine_change(self):
        seen = set()
        for i in range(6):
            Image.new("RGB", (96, 60), (10 * i, 40, 180)).save(self.gen)
            self.assertTrue(preview_message(self.case, seen, responses=False))
        record = self.record_review(6)
        good = record.read_bytes()
        Image.new("RGB", (96, 60), "orange").save(self.gen)
        for invalid in [b"{", b"null", b"{}",
                        json.dumps({"ok": True, "verdict": "NEEDS_REFINEMENT",
                                    "reviewed_files": {"example_output/preview.png": "unrelated",
                                                       "figure_ref/original_figure.png": "other"}}).encode()]:
            record.write_bytes(invalid)
            self.assertIsNone(preview_message(self.case, seen, responses=False))
        self.record_review(6, "PASS")
        self.assertIsNone(preview_message(self.case, seen, responses=False))
        self.record_review(6, reused_review=True)
        self.assertIsNone(preview_message(self.case, seen, responses=False))
        record.write_bytes(good)
        self.assertTrue(preview_message(self.case, seen, responses=False))
        Image.new("RGB", (96, 60), "green").save(self.gen)
        self.assertIsNone(preview_message(self.case, seen, responses=False))
        self.record_review(7)
        self.assertTrue(preview_message(self.case, seen, responses=False))
        self.assertEqual(len(seen), 8)

    def test_png_metadata_rewrites_do_not_spend_a_pair(self):
        seen = set()
        self.assertTrue(preview_message(self.case, seen, responses=True))
        info = PngInfo()
        info.add_text("comment", "new encoder")
        Image.new("RGB", (96, 60), "red").save(self.gen, pnginfo=info)
        self.assertIsNone(preview_message(self.case, seen, responses=True))
        self.assertEqual(len(seen), 1)

    def test_different_aspects_use_equal_width_without_stretching(self):
        Image.new("RGB", (840, 1680), "red").save(self.gen)
        Image.new("RGB", (1000, 500), "blue").save(self.ref)
        message = preview_message(self.case, set(), responses=True)
        payload = message["content"][1]["image_url"]
        with Image.open(BytesIO(base64.b64decode(payload.split(",")[1]))) as chart:
            self.assertLessEqual(chart.width * chart.height, 1_510_000)
            def limits(x):
                mask = chart.crop((x, 30, x + 840, chart.height)).convert("L").point(lambda p: 255 if p < 160 else 0)
                left, top, right, bottom = mask.getbbox()
                return right - left, bottom - top
            self.assertEqual(limits(0), (400, 800))
            self.assertEqual(limits(852), (400, 200))

    def test_reject_linked_directory(self):
        outside = self.case.parent / "previous_job"
        self.ref.parent.rename(outside)
        try:
            self.ref.parent.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Directory links unavailable")
        self.assertIsNone(preview_message(self.case, set(), responses=True))

    @patch("tools.provider_check.OpenAIProvider")
    @patch("random.SystemRandom.sample", return_value=["blue", "red", "green", "black"])
    def test_vision_check_fails_on_wrong_order_and_redacts_errors(self, sample, provider):
        from tools.provider_check import check_provider
        call = provider.return_value.analyze_images_prompt
        provider.return_value.model = "test"
        call.side_effect = ["blue red green black", "green black blue red", RuntimeError("private")]
        self.assertTrue(check_provider("openai-vision")["available"])
        images = call.call_args.args[0]
        self.assertEqual(len(images), 2)
        self.assertTrue(all(not path.exists() for _, path in images))
        self.assertFalse(check_provider("openai-vision")["available"])
        result = check_provider("openai-vision")
        self.assertFalse(result["available"])
        self.assertNotIn("private", str(result))

    @patch("providers.openai_provider.time.sleep")
    @patch("providers.openai_provider.requests.post")
    def test_rate_limit_cannot_change_vision_model_or_route(self, post, sleep):
        import os
        import requests
        from tools.notebook_report_renderer import analysis_environment
        primary = OpenAIProvider(api_key="primary", base_url="https://relay.invalid/v1",
                                 model="gpt-5", reasoning_effort="high")
        def busy():
            r = requests.Response()
            r.status_code = 429
            r._content = b"busy"
            return r
        post.side_effect = [busy() for _ in range(4)]
        with patch("os.environ", dict(os.environ, OPENAI_VISION_FALLBACK_API_KEY="backup",
                                     OPENAI_VISION_FALLBACK_MODEL="gpt-5-mini")):
            self.assertNotIn("OPENAI_VISION_FALLBACK_API_KEY", analysis_environment())
            with self.assertRaisesRegex(APIError, "429"):
                primary.analyze_images_prompt([("test", self.ref)], "read")
        self.assertEqual(post.call_count, 4)
        for call in post.call_args_list:
            self.assertEqual(call.args[0], "https://relay.invalid/v1/responses")
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer primary")
            self.assertEqual(call.kwargs["json"]["model"], "gpt-5")
            self.assertEqual(call.kwargs["json"]["reasoning"], {"effort": "high"})
        self.assertEqual(sleep.call_count, 3)

    @patch("providers.openai_provider.requests.post")
    def test_verify_model_and_effort_before_consuming_tool_calls_or_reviews(self, post):
        with patch("providers.openai_provider.load_dotenv"), patch(
                "providers.openai_provider.os.environ", {"OPENAI_STRICT_MODEL": "1"}):
            provider = OpenAIProvider(api_key="fixture", model="gpt-6.2-sol", reasoning_effort="high")
        post.return_value = reply()
        data = post.return_value.json.return_value
        data.update(model=provider.model, reasoning={"effort": "high"})
        provider.chat_with_tools(self.messages)
        provider.analyze_images_prompt([("test", self.ref)], "read")
        self.assertEqual(provider.usage["verified_responses"], 2)
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["json"]["model"], provider.model)
            self.assertEqual(call.kwargs["json"]["reasoning"], {"effort": "high"})
        for model, reasoning in [("other", {"effort": "high"}), (provider.model, None),
                                 (provider.model, {"effort": "medium"})]:
            provider.start_usage_window()
            data.update(model=model, reasoning=reasoning)
            with self.assertRaisesRegex(APIError, "did not match"):
                provider.analyze_images_prompt([("test", self.ref)], "read")
            with self.assertRaisesRegex(APIError, "did not match"):
                provider.chat_with_tools(self.messages)
        self.assertEqual(post.call_count, 5)

    @patch("providers.openai_provider.requests.post")
    def test_vision_backup_does_not_bypass_quota(self, post):
        import os
        provider = self.agent.provider
        post.return_value = reply(429, "insufficient_quota")
        with patch("os.environ", dict(os.environ, OPENAI_VISION_FALLBACK_API_KEY="backup",
                                     OPENAI_VISION_FALLBACK_MODEL="gpt-5-mini")):
            with self.assertRaises(QuotaExhausted):
                provider.analyze_images_prompt([("test", self.ref)], "read")
        self.assertEqual(post.call_count, 1)
        self.assertNotIn("vision_fallback_attempts", provider.usage)
