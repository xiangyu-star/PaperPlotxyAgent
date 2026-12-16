"""Offline transport timing fixtures. Never start a worker or make a network request."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import requests

from providers.openai_provider import OpenAIProvider, _post_with_rate_limit
from scripts.blind_summary import summarize
from tools.pipeline_status import pipeline_session, pipeline_status


def reply(status):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps({"model": "gpt-6.2-sol", "reasoning": {"effort": "high"},
                                    "output": [{"type": "message", "content": [
                                        {"type": "output_text", "text": "ok"}]}],
                                    "private": "private-response"}).encode()
    return response


class ProviderProgressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.case = self.root / "case16"
        self.work = self.case / "jobs/trial/_work"
        self.progress = self.work / "progress.json"
        self.state = self.root / "state.json"
        self.state.write_text('{"active":[16]}')
        self.now = time.time()

    def read(self):
        raw = self.progress.read_text(encoding="utf-8")
        for marker in ("private-", "https:", "Authorization", "Bearer"):
            self.assertNotIn(marker, raw)
        return json.loads(raw)

    @patch("providers.openai_provider.requests.post")
    def test_responses_preserves_optional_fields_without_relaxing_model_check(self, post):
        post.return_value = reply(200)
        with patch.dict(os.environ, {"OPENAI_STRICT_MODEL": "1"}), patch("providers.openai_provider.load_dotenv"):
            provider = OpenAIProvider(api_key="fixture", base_url="https://fixture.invalid/responses",
                                      model="gpt-6.2-sol", reasoning_effort="high")
        schema = {"type": "object", "required": ["path"],
                  "properties": {"path": {"type": "string"}, "context": {"type": "object"}}}
        tools = [{"type": "function", "function": {"name": "optional", "parameters": schema}},
                 {"type": "function", "function": {"name": "fixed", "strict": True, "parameters": {
                     "type": "object", "properties": {}, "required": [], "additionalProperties": False}}}]
        provider.chat_with_tools([{"role": "user", "content": "test"}], tools=tools)
        payload = post.call_args.kwargs["json"]
        self.assertEqual([t["strict"] for t in payload["tools"]], [False, True])
        self.assertEqual(payload["tools"][0]["parameters"], schema)
        self.assertTrue(provider.strict_model)
        self.assertEqual(provider.usage["verified_responses"], 1)

    def test_denial_preserves_status_without_echoing_or_replaying_a_request(self):
        for status, body, reason in [
                (401, b"private-host", "authentication_required"),
                (403, b"<!DOCTYPE html><title>private-host</title>", "http_403_html"),
                (403, b'{"error":{"type":"permission_denied","message":"private-input"}}', "insufficient_permissions"),
                (403, b'{"error":{"code":"request_too_large"}}', "request_size"),
                (403, b'{"error":{"code":"content_policy_violation"}}', "request_policy"),
                (403, b'{"error":{"type":"rate_limit_error"}}', "rate_limit"),
                (403, b'{"error":{"code":"private-secret"}}', "http_403_json"),
                (403, b'{"error":["private-key"]}', "access_denied"),
                (403, b"\xff", "access_denied")]:
            r = reply(status)
            r._content = body
            with self.subTest(status=status, reason=reason), pipeline_session(self.work) as record, \
                    patch("providers.openai_provider.requests.post", return_value=r) as post:
                record(stage="stage2_reconstruction", step=1, tool=None)
                observed = _post_with_rate_limit("https://private-host", json={"input": []},
                                                 planner_preview={"content": "private-image"})
                self.assertIs(observed, r)
                self.assertEqual(post.call_count, 1)
                self.assertEqual(self.read()["provider_stats"]["last_issue"], reason)

    def test_precharge_failure_is_a_billing_stop_even_if_small_requests_succeeded(self):
        from providers.llm_provider import QuotaExhausted
        for status, code in ((403, "insufficient_user_quota"), (429, "insufficient_token_quota"),
                             (402, "billing_hard_limit_reached"), (400, "insufficient_quota")):
            r = reply(status)
            r._content = json.dumps({"error": {"code": code, "type": "new_api_error",
                                               "message": "private-precharge-amount"}}).encode()
            with self.subTest(code=code), pipeline_session(self.work), \
                    patch("providers.openai_provider.requests.post", side_effect=[reply(200), r]) as post, \
                    patch("providers.openai_provider.time.sleep") as wait:
                _post_with_rate_limit("https://private-host", json={"input": []})
                with self.assertRaises(QuotaExhausted) as caught:
                    _post_with_rate_limit("https://private-host", json={"input": []},
                                          planner_preview={"content": "private-image"})
                self.assertNotIn("private-", str(caught.exception))
                self.assertEqual(post.call_count, 2)
                self.assertEqual(self.read()["provider_stats"]["last_issue"], "billing_restriction")
                wait.assert_not_called()

    def test_generic_quota_code_does_not_turn_a_rate_limit_into_a_billing_stop(self):
        r = reply(429)
        r._content = b'{"error":{"code":"quota_exceeded","type":"rate_limit_error"}}'
        with pipeline_session(self.work), \
                patch("providers.openai_provider.requests.post", side_effect=[r, reply(200)]) as post, \
                patch("providers.openai_provider.time.sleep") as wait:
            observed = _post_with_rate_limit("https://private-host", json={"input": []})
        self.assertEqual(observed.status_code, 200)
        self.assertEqual(post.call_count, 2)
        wait.assert_called_once()
        self.assertEqual(self.read()["provider_stats"]["last_issue"], "rate_limit")

    def test_real_wait_boundaries_are_timed_without_publishing_content_or_new_steps(self):
        responses = iter((requests.ReadTimeout("private-read"), requests.ConnectionError("private-host"),
                          reply(429), reply(200)))
        reasons = []

        def send(*args, **kwargs):
            data = self.read()
            self.assertEqual(data["provider_activity"]["phase"], "request")
            self.assertEqual(data["provider_activity"]["attempt"], len(reasons) + 1)
            if not reasons:
                self.now += 65
                self.assertIn("已等待 65 秒（慢请求）", summarize(self.case)[2])
                self.assertEqual(self.read()["updated"], data["updated"])
            action = next(responses)
            if isinstance(action, Exception):
                raise action
            return action

        def wait(delay):
            data = self.read()["provider_activity"]
            self.assertEqual(data["phase"], "retry_wait")
            reasons.append(data["reason"])
            self.assertIn("秒后重试", summarize(self.case)[2])
            self.now += delay
            self.assertIn("等候新记录", summarize(self.case)[2])

        with patch("providers.openai_provider.load_dotenv"), patch("time.time", side_effect=lambda: self.now), \
                patch("providers.openai_provider.requests.post", side_effect=send), \
                patch("providers.openai_provider.time.sleep", side_effect=wait), \
                patch("providers.openai_provider.random.uniform", return_value=0.5), \
                pipeline_session(self.work) as record:
            record(stage="stage2_reconstruction", step=29, tool=None, budget={"used": 52, "limit": 160})
            provider = OpenAIProvider(api_key="private-key", base_url="https://private-host.invalid",
                                      model="gpt-6.2-sol", reasoning_effort="high")
            provider.chat_with_tools([{"role": "user", "content": "private-prompt"}])
            self.assertEqual(reasons, ["read_timeout", "connection_error", "rate_limit"])
            data = self.read()
            self.assertNotIn("provider_activity", data)
            self.assertEqual(data["provider_stats"]["requests"], 4)
            self.assertEqual(data["provider_stats"]["longest_seconds"], 65)
            self.assertEqual(data["budget"], {"used": 52, "limit": 160})
            record(status="INCOMPLETE")
        row = summarize(self.case)
        self.assertNotIn("已等待", row[2])
        self.assertIn("慢请求 × 1", row[-1])
        self.assertIn("最长 65.0 秒", row[-1])
        self.assertIn("接口等待重试 × 3", row[-1])

    def test_vision_attempt_interruption_and_missing_heartbeat_are_not_live_progress(self):
        def send(*args, **kwargs):
            active = summarize(self.case)[2]
            self.assertIn("视觉请求第 1 次", active)
            os.utime(self.state, (self.now - 180, self.now - 180))
            self.assertIn("最后记录", summarize(self.case)[2])
            self.assertNotIn("已等待", summarize(self.case)[2])
            raise requests.ConnectTimeout("private-transport")

        with patch("providers.openai_provider.requests.post", side_effect=send), \
                self.assertRaises(requests.ConnectTimeout), pipeline_session(self.work) as record:
            record(stage="stage2_reconstruction", step=29, tool="visual_critique_figures")
            _post_with_rate_limit("private-endpoint")
        self.assertEqual(self.read()["provider_stats"]["last_issue"], "connect_timeout")
        self.assertNotIn("provider_activity", pipeline_status(self.work))
        self.assertEqual(self.read()["status"], "INTERRUPTED")
        saved = self.progress.read_bytes()
        with patch("providers.openai_provider.requests.post", return_value=reply(200)):
            _post_with_rate_limit("private-endpoint")
        self.assertEqual(self.progress.read_bytes(), saved)

    def test_legacy_progress_does_not_infer_a_request_or_retry(self):
        self.work.mkdir(parents=True)
        events = [{"event": "planner_retry", "reason": "connection_reset"},
                  {"event": "planner_retry", "reason": "private-host"}]
        self.progress.write_text(json.dumps({"step": 29, "stage": "stage2_reconstruction", "status": "RUNNING",
                                             "tool": None, "started": self.now - 400, "updated": self.now - 300,
                                             "budget": {"events": events}}))
        with patch("time.time", return_value=self.now):
            row = summarize(self.case)
        self.assertIn("距上次上报 300 秒", row[2])
        self.assertNotIn("请求", row[2])
        self.assertEqual(row[5], "1.7")
        self.assertIn("请求重试（连接重置）", row[-1])
        self.assertNotIn("private-host", row[-1])
