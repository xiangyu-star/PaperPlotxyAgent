"""Offline fixtures for transfer progress and continuity. Never opens a socket."""
from contextlib import nullcontext
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import requests
from unittest.mock import Mock, patch

from urllib3.exceptions import ProtocolError
from urllib3.response import HTTPResponse

from agent.react_tool_agent import build_default_registry
from agent.source_recovery import SourceRecovery
from scripts.blind_summary import summarize
from tools.download_watch import DownloadWatch
from tools.pipeline_status import pipeline_session


class DownloadWatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name) / "case01"
        self.root = self.case
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.work = self.root / "jobs/trial/_work"
        self.work.mkdir(parents=True)
        self.registry = build_default_registry(self.root)
        self.registry.active_work = self.work
        self.args = {"url": "https://private.invalid/secret-file.bin?key=private",
                     "rel_path": "trial/_work/private.bin"}
        self.dest = self.work / "private.bin"
        self.mib = 1 << 20

    def run_transfer(self, response):
        with patch("requests.get", return_value=nullcontext(response)) as get:
            result = json.loads(self.registry.execute("download_to_job", self.args))
        self.assertEqual(get.call_count, 1)
        return result, get.call_args.kwargs["headers"]

    def test_progress_sanitized_rate_limited_and_cleared(self):
        with patch("tools.download_watch.monotonic", side_effect=[0, 1, 2, 15, 16, 30, 33]), \
                pipeline_session(self.work) as record:
            (self.case / "host.running").touch()
            record(stage="stage1_discovery", tool="download_to_job", step=3, budget={"used": 3})
            path = self.work / "progress.json"
            response = Mock(status_code=200, headers={"Content-Length": str(6 * self.mib)}, url=self.args["url"])
            def body():
                for expected in (0, 0, 0, 3, 3, 5):
                    raw = path.read_text(encoding="utf8")
                    self.assertNotIn("private", raw)
                    data = json.loads(raw)
                    self.assertEqual(data["download_activity"], {"received_bytes": expected * self.mib,
                                                                "total_bytes": 6 * self.mib})
                    self.assertNotIn("provider_stats", data)
                    self.assertEqual(data["budget"], {"used": 3})
                    self.assertEqual(data["step"], 3)
                    if expected == 3:
                        self.assertIn("3.0 / 6.0 MiB", summarize(self.case)[2])
                    yield b"x" * self.mib
            response.iter_content.return_value = body()
            self.assertTrue(self.run_transfer(response)[0]["ok"])
            record(step=3, tool="read_local_file")
            self.assertNotIn("download_activity", json.loads(path.read_bytes()))
            self.assertNotIn("MiB", summarize(self.case)[2])
        initial = path.read_bytes()
        DownloadWatch(0, 123, True)
        self.assertEqual(path.read_bytes(), initial)

    def test_drip_feed_keeps_verified_resume_and_old_complete_file(self):
        self.dest.write_bytes(b"old complete")
        body = b"z" * self.mib
        # The raw adapter can return one byte, well below the iter_content buffer.
        response = Mock(status_code=200, headers={"Content-Length": str(len(body)), "ETag": '"rev"'},
                        url=self.args["url"])
        response.raw = HTTPResponse(body=io.BytesIO(body), preload_content=False)
        response.raw.read1 = Mock(side_effect=[b"z", b"z", AssertionError("unexpected read")])
        self.args["url"] += "&md5=" + hashlib.md5(body, usedforsecurity=False).hexdigest()
        with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240]):
            stopped, _ = self.run_transfer(response)
        self.assertEqual(stopped["failure_kind"], "slow_transfer")
        self.assertTrue(stopped["retryable"] and stopped["resumable"])
        self.assertEqual(stopped["partial_bytes"], 2)
        self.assertEqual(stopped["expected_bytes"], len(body))
        self.assertEqual(self.dest.read_bytes(), b"old complete")
        state = SourceRecovery()
        state.observe("download_to_job", self.args, json.dumps(stopped))
        route, = state.remaining(self.work, False)["untried_links"]
        self.assertEqual(route["kind"], "resume_download")
        self.assertEqual(route["rel_path"], self.args["rel_path"])
        response = Mock(status_code=206, url=self.args["url"],
                        headers={"Content-Range": f"bytes 2-{len(body)-1}/{len(body)}", "ETag": '"rev"'})
        response.raw = HTTPResponse(body=io.BytesIO(body[2:]), preload_content=False)
        result, headers = self.run_transfer(response)
        self.assertEqual(headers["Range"], "bytes=2-")
        self.assertEqual(headers["If-Range"], '"rev"')
        self.assertTrue(result["ok"] and result["md5_verified"])
        self.assertEqual(result["resumed_from"], 2)
        self.assertEqual(self.dest.read_bytes(), body)
        self.assertEqual(result["sha256"], hashlib.sha256(body).hexdigest())

    def test_repeated_slow_resume_does_not_request_another_retry(self):
        state = SourceRecovery()
        for i in (0, 2):
            headers = {"ETag": '"rev"', "Content-Length": str(self.mib - i)}
            if i:
                headers["Content-Range"] = f"bytes {i}-{self.mib - 1}/{self.mib}"
            response = Mock(status_code=206 if i else 200, headers=headers, url=self.args["url"])
            response.iter_content.return_value = [b"x", b"y"]
            with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240]):
                result, _ = self.run_transfer(response)
            self.assertEqual(result["partial_bytes"], i + 2)
            self.assertEqual(result["retryable"], i == 0)
            self.assertTrue(result["resumable"])
            state.observe("download_to_job", self.args, json.dumps(result))
            self.assertEqual(bool(state.hint(self.work, False)), i == 0)
        bad = Mock(status_code=206, url=self.args["url"],
                   headers={"ETag": '"other"', "Content-Range": f"bytes 4-{self.mib-1}/{self.mib}"})
        self.assertFalse(self.run_transfer(bad)[0]["resumable"])
        self.assertFalse(self.dest.exists())

    def test_short_dip_large_fast_file_and_final_tail_are_not_stopped(self):
        for total, sizes, resumable in [
            (100 * self.mib, [1024, 2*self.mib, 2*self.mib + 1024], True),
            (2**31, [self.mib, 2*self.mib, 3*self.mib], True),
            (320000, [120000, 240000, 320000], True),
            (100 * self.mib, [1, 2, 3], False),
            (None, [1, 2, 3], True),
        ]:
            with self.subTest(total=total, resumable=resumable), \
                    patch("tools.download_watch.monotonic", side_effect=[0, 120, 240, 360]):
                watch = DownloadWatch(0, total, resumable)
                self.assertFalse(any(watch.too_slow(n) for n in sizes))

    def test_declined_ranges_complete_without_discarding_the_only_stream(self):
        response = Mock(status_code=200, headers={"Content-Length": "100", "ETag": '"v"',
                                                  "Accept-Ranges": "none"}, url=self.args["url"])
        response.iter_content.return_value = [b"x", b"y", b"z"*98]
        with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240, 360]):
            result, _ = self.run_transfer(response)
        self.assertTrue(result["ok"])
        self.assertEqual(self.dest.read_bytes(), b"xy" + b"z"*98)

    def test_large_archive_gets_bounded_grace_for_a_progressing_tail(self):
        # The first window above 75% follows a long healthy stream. With
        # 4 KB/s remaining, avoid a new request for the last four windows.
        with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240, 360, 480, 600, 720, 840]):
            watch = DownloadWatch(0, 14000000, True)
            sizes = [11000000, 11480000, 11960000, 12440000, 12920000, 13400000, 13880000]
            self.assertFalse(any(watch.too_slow(n) for n in sizes))

    def test_tail_grace_never_renews_or_excuses_a_stalled_or_distant_finish(self):
        with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240, 360]):
            watch = DownloadWatch(11000000, 14000000, True)
            self.assertFalse(watch.too_slow(11480000))
            self.assertFalse(watch.too_slow(11960000))
            self.assertTrue(watch.too_slow(11960001))
        with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240, 360, 480]):
            watch = DownloadWatch(11000000, 14000000, True)
            self.assertFalse(watch.too_slow(11480000))
            self.assertFalse(watch.too_slow(11960000))
            self.assertFalse(watch.too_slow(12440000))
            self.assertTrue(watch.too_slow(12740000))
        for initial, total in [(10000000, 15000000), (66000000, 80000000)]:
            with patch("tools.download_watch.monotonic", side_effect=[0, 120, 240]):
                watch = DownloadWatch(initial, total, True)
                self.assertFalse(watch.too_slow(initial + 480000))
                self.assertTrue(watch.too_slow(initial + 960000))

    def test_file_proxy_is_opt_in_separate_from_model_and_invisible_to_analysis(self):
        from tools.notebook_report_renderer import analysis_environment
        model = "http://model.invalid:8443"
        data = "http://files.invalid:8000"
        response = Mock(status_code=200, headers={"Content-Length": "4"}, url=self.args["url"])
        response.iter_content.return_value = [b"test"]
        for proxy in ("", data):
            with patch.dict(os.environ, {"OPENAI_HTTPS_PROXY": model, "PAPERPLOT_DOWNLOAD_PROXY": proxy}), \
                    patch("requests.get", return_value=nullcontext(response)) as get:
                result = json.loads(self.registry.execute("download_to_job", self.args))
                self.assertTrue(result["ok"])
                self.assertNotIn(data, str(result))
                self.assertNotIn(model, str(get.call_args))
                self.assertEqual(get.call_args.kwargs.get("proxies"), {"https": data} if proxy else None)
                self.assertIsNot(get.call_args.kwargs.get("verify"), False)
                self.assertNotIn("PAPERPLOT_DOWNLOAD_PROXY", analysis_environment(r=True))
        with patch.dict(os.environ, {"PAPERPLOT_DOWNLOAD_PROXY": "http://confidential:secret@host:80"}), \
                patch("requests.get") as get:
            result = json.loads(self.registry.execute("download_to_job", self.args))
            self.assertEqual(result["failure_kind"], "configuration")
            self.assertNotIn("confidential", str(result))
            get.assert_not_called()

    def test_retry_pre_header_interruption_once_without_losing_range_or_revision(self):
        response = Mock(status_code=200, headers={"Content-Length": "6", "ETag": '"r1"'},
                        url=self.args["url"])
        response.iter_content.return_value = [b"abc"]
        stopped, _ = self.run_transfer(response)
        self.assertEqual(stopped["partial_bytes"], 3)
        second = Mock(status_code=206, headers={"Content-Range": "bytes 3-5/6", "ETag": '"r1"'},
                      url=self.args["url"])
        second.iter_content.return_value = [b"def"]
        eof = requests.exceptions.SSLError("unexpected EOF while reading: private")
        with patch("requests.get", side_effect=[eof, nullcontext(second)]) as get, \
                patch("agent.react_tool_agent.time.sleep") as wait:
            result = json.loads(self.registry.execute("download_to_job", self.args))
        wait.assert_called_once_with(2)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0], get.call_args_list[1])
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=3-")
        self.assertEqual(get.call_args.kwargs["headers"]["If-Range"], '"r1"')
        self.assertEqual(result["opening_retry"], "tls_interrupted")
        self.assertEqual(self.dest.read_bytes(), b"abcdef")
        self.assertEqual(result["sha256"], hashlib.sha256(b"abcdef").hexdigest())

    def test_no_retry_on_certificate_errors_and_no_loop_on_repeated_eof(self):
        eof = requests.exceptions.SSLError("unexpected EOF while reading: private")
        trust = requests.exceptions.SSLError("certificate verify failed: private")
        reset = requests.ConnectionError(ConnectionResetError("private"))
        for failures, kind in [([trust], "tls_error"), ([eof, trust], "tls_error"),
                               ([reset, eof], "repeated_interruption")]:
            with patch("requests.get", side_effect=failures) as get, \
                    patch("agent.react_tool_agent.time.sleep") as wait:
                result = json.loads(self.registry.execute("download_to_job", self.args))
            self.assertEqual(get.call_count, len(failures))
            self.assertEqual(wait.call_count, len(failures)-1)
            self.assertEqual(result["failure_kind"], kind)
            self.assertFalse(result["ok"] or result["retryable"])
            self.assertNotIn("private", str(result))
            self.assertFalse(self.dest.exists())

    def test_transport_error_keeps_checkpoint_without_exposing_message(self):
        response = Mock(status_code=200, headers={"Content-Length": str(self.mib), "ETag": '"v"'},
                        url=self.args["url"])
        response.raw = HTTPResponse(body=io.BytesIO(), preload_content=False)
        response.raw.read1 = Mock(side_effect=[b"abc", ProtocolError("private network details")])
        result, _ = self.run_transfer(response)
        self.assertTrue(result["retryable"])
        self.assertEqual(result["partial_bytes"], 3)
        self.assertNotIn("private", str(result))
        self.assertFalse(self.dest.exists())
