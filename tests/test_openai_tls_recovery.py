"""Exercise provider transport recovery with offline requests fixtures."""

import errno
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, call, patch

from PIL import Image
import requests
from urllib3.exceptions import MaxRetryError, ProtocolError, ProxyError, SSLError

from agent.react_tool_agent import ReActToolAgent
from agent.step_budget import StepBudget
from providers.llm_provider import APIError, ConfigurationError
from providers.openai_provider import OpenAIProvider, request_failure


def tls_eof():
    error = ssl.SSLEOFError(8, "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol")
    return requests.exceptions.SSLError(MaxRetryError(None, "/v1/responses", SSLError(error)))


def provider_reply(model, answer="ok", output=None):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": answer}}],
        "output": output if output is not None else [
            {"type": "message", "content": [{"type": "output_text", "text": answer}]},
        ],
        "usage": {"total_tokens": 12},
    }).encode()
    return response


class OpenAITLSRecoveryTests(unittest.TestCase):
    def setUp(self):
        cleanup = ExitStack()
        self.addCleanup(cleanup.close)
        cleanup.enter_context(patch("providers.openai_provider.load_dotenv"))
        cleanup.enter_context(patch("providers.openai_provider.os.environ", {}))
        self.post = cleanup.enter_context(patch("providers.openai_provider.requests.post"))
        self.sleep = cleanup.enter_context(patch("providers.openai_provider.time.sleep"))
        self.root = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
        self.messages = [{"role": "user", "content": "check"}]
        self.tools = [{"type": "function", "function": {"name": "read_local_file"}}]
        self.image = self.root / "panel.png"
        Image.new("RGB", (8, 8)).save(self.image)

    def provider(self, model):
        return OpenAIProvider(api_key="fixture", model=model, base_url="https://provider.invalid/v1",
                              reasoning_effort="high")

    def test_visual_call_identity_traces_actual_payload_without_revealing_it(self):
        provider = self.provider("gpt-6.2-sol")
        provider.strict_model = True
        reply = provider_reply(provider.model)
        reply._content = json.dumps({**reply.json(), "reasoning": {"effort": "high"},
                                     "id": "sensitive-response-id"}).encode()
        self.post.return_value = reply
        calls = []
        for prompt in ("compare", "compare", "contrast", "contrast"):
            if len(calls) == 3:
                Image.new("RGB", (8, 8), "red").save(self.image)
            self.assertEqual(provider.analyze_images_prompt([("x", self.image)], prompt), "ok")
            trace = provider.last_visual_call
            self.assertTrue(trace["profile_verified"])
            self.assertEqual(set(trace), {"input_sha256", "profile_verified", "invocation", "response_id_sha256"})
            self.assertNotIn("sensitive", json.dumps(trace))
            self.assertNotIn(prompt, json.dumps(trace))
            calls.append(trace)
        self.assertEqual(len({v["invocation"] for v in calls}), 4)
        self.assertEqual(len({v["input_sha256"] for v in calls}), 3)
        self.assertEqual(len({v["response_id_sha256"] for v in calls}), 1)
        self.post.return_value = provider_reply("different-profile")
        with self.assertRaises(APIError):
            provider.analyze_images_prompt([("x", self.image)], "compare")
        self.assertIsNone(provider.last_visual_call)

    def test_large_review_coalesces_default_read_retries_without_switching_request_or_model(self):
        provider = self.provider("gpt-6.2-sol")
        provider.strict_model = True
        reply = provider_reply(provider.model)
        reply._content = json.dumps({**reply.json(), "reasoning": {"effort": "high"}}).encode()
        self.post.side_effect = [requests.ReadTimeout(), reply]
        images = [(k, self.image) for k in ("reference", "render", "details")]
        self.assertEqual(provider.analyze_images_prompt(images, "compare"), "ok")
        first, second = self.post.call_args_list
        self.assertEqual(first.args, second.args)
        self.assertEqual(first.kwargs["json"], second.kwargs["json"])
        self.assertEqual(first.kwargs["timeout"], 180)
        self.assertEqual(second.kwargs["timeout"], (30, 300))
        self.assertEqual(provider.usage["verified_responses"], 1)
        self.assertEqual(provider.usage["total"], 12)
        self.sleep.assert_called_once_with(2)

    def test_final_long_read_does_not_gain_a_third_attempt_on_failure(self):
        images = [(k, self.image) for k in ("one", "two", "three")]
        unavailable = requests.Response()
        unavailable.status_code = 503
        unavailable._content = b"unavailable"
        for final in (requests.ReadTimeout(), requests.ConnectTimeout(), unavailable):
            with self.subTest(reason=type(final).__name__):
                self.post.reset_mock()
                self.sleep.reset_mock()
                self.post.side_effect = [requests.ReadTimeout(), final]
                with self.assertRaises(APIError):
                    self.provider("gpt-6.2-sol").analyze_images_prompt(images, "compare")
                self.assertEqual(self.post.call_count, 2)
                self.sleep.assert_called_once_with(2)

    def test_connection_failures_probes_and_custom_limits_do_not_change_vision_timeouts(self):
        for n, limit, failure in ((1, 180, requests.ReadTimeout), (3, 12, requests.ReadTimeout),
                                  (4, 180, requests.ConnectTimeout)):
            with self.subTest(n=n, limit=limit):
                self.post.reset_mock()
                self.sleep.reset_mock()
                self.post.side_effect = [failure(), failure(), provider_reply("gpt-5")]
                data = [(str(i), self.image) for i in range(n)]
                self.assertEqual(self.provider("gpt-5").analyze_images_prompt(data, "compare", timeout=limit), "ok")
                self.assertEqual([c.kwargs["timeout"] for c in self.post.call_args_list], [limit] * 3)
                self.assertEqual(self.sleep.call_args_list, [call(2), call(4)])

    def test_explicit_https_proxy_reaches_only_model_requests_on_both_routes(self):
        proxy = "http://host.docker.internal:8888"
        with patch("providers.openai_provider.os.environ", {"OPENAI_HTTPS_PROXY": proxy}):
            from tools.notebook_report_renderer import analysis_environment
            self.assertNotIn("OPENAI_HTTPS_PROXY", analysis_environment())
            for model in ("gpt-5", "gpt-4o"):
                provider = self.provider(model)
                self.post.return_value = provider_reply(model)
                provider.chat(self.messages)
                provider.chat_with_tools(self.messages, self.tools)
                provider.analyze_images_prompt([("sample", self.image)], "inspect")
        self.assertEqual(self.post.call_count, 6)
        for request in self.post.call_args_list:
            self.assertEqual(request.kwargs["proxies"], {"https": proxy})
            self.assertNotIn(proxy, repr(request.kwargs["json"]))
            self.assertTrue(request.args[0].startswith("https://provider.invalid/"))
            self.assertIsNot(request.kwargs.get("verify"), False)
        self.assertEqual(self.provider("gpt-5")._routing(), {})
        with patch("providers.openai_provider.os.environ", {"OPENAI_HTTPS_PROXY": proxy,
                                                            "OPENAI_DISABLE_PROXY": "1"}):
            self.assertEqual(self.provider("gpt-5")._routing()["proxies"], {"http": "", "https": ""})

    def test_model_proxy_rejects_embedded_credentials_and_malformed_urls(self):
        for value in ("http://private:token@host:80", "http://host:80/?token=private",
                      "https://host:x", "http://host:70000", "ftp://host:123", "https://host:443/path"):
            with patch("providers.openai_provider.os.environ", {"OPENAI_HTTPS_PROXY": value}):
                with self.assertRaises(ConfigurationError) as error:
                    self.provider("gpt-5")
                self.assertNotIn("private", str(error.exception))
        self.post.assert_not_called()

    def test_eof_recovers_text_and_vision_on_both_api_routes(self):
        routes = [
            ("text chat", "gpt-4o", "chat/completions", lambda p: p.chat(self.messages)),
            ("tool chat", "gpt-4o", "chat/completions",
             lambda p: p.chat_with_tools(self.messages, self.tools)["content"]),
            ("tool Responses", "gpt-5", "responses",
             lambda p: p.chat_with_tools(self.messages, self.tools)["content"]),
            ("vision chat", "gpt-4o", "chat/completions",
             lambda p: p.analyze_images_prompt([("sample", self.image)], "read")),
            ("vision Responses", "gpt-5", "responses",
             lambda p: p.analyze_images_prompt([("sample", self.image)], "read")),
        ]
        for label, model, path, invoke in routes:
            with self.subTest(route=label):
                provider = self.provider(model)
                self.post.reset_mock()
                self.sleep.reset_mock()
                self.post.side_effect = [tls_eof(), provider_reply(model)]

                self.assertEqual(invoke(provider), "ok")
                self.assertEqual(self.post.call_count, 2)
                self.assertEqual(self.post.call_args_list[0], self.post.call_args_list[1])
                self.assertEqual(self.post.call_args.args[0], f"https://provider.invalid/v1/{path}")
                self.assertNotIn("verify", self.post.call_args.kwargs)
                self.assertEqual(provider.usage["total"], 12)
                self.sleep.assert_called_once_with(2)

    def test_wrapped_connection_reset_recovers(self):
        reset = requests.ConnectionError(
            ProtocolError("Connection aborted.", ConnectionResetError(errno.ECONNRESET, "peer reset"))
        )
        self.post.side_effect = [reset, provider_reply("gpt-4o")]
        provider = self.provider("gpt-4o")

        self.assertEqual(provider.chat(self.messages), "ok")
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(request_failure(reset), ("connection_reset", True))

    def test_responses_rejects_tls_trust_and_protocol_failures_immediately(self):
        certificate = ssl.SSLCertVerificationError(1, "certificate verify failed")
        failures = {
            "proxy certificate": lambda: requests.exceptions.ProxyError(
                MaxRetryError(None, "/v1/responses", ProxyError("proxy", SSLError(certificate)))
            ),
            "hostname": lambda: requests.exceptions.SSLError("Hostname mismatch"),
            "protocol": lambda: requests.exceptions.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number"),
            "unknown SSL": lambda: requests.exceptions.SSLError("Unknown SSL issue"),
        }
        routes = {
            "tool": lambda p: p.chat_with_tools(self.messages, self.tools),
            "vision": lambda p: p.analyze_images_prompt([("sample", self.image)], "read"),
        }
        for route, invoke in routes.items():
            for label, failure in failures.items():
                with self.subTest(route=route, failure=label):
                    provider = self.provider("gpt-5")
                    self.post.reset_mock()
                    self.post.side_effect = failure()

                    with self.assertRaises(APIError) as error:
                        invoke(provider)
                    self.assertEqual(request_failure(error.exception), ("tls_error", False))
                    self.assertEqual(self.post.call_count, 1)
                    self.sleep.assert_not_called()

    def test_persistent_eof_ends_after_two_provider_retries(self):
        self.post.side_effect = [tls_eof() for _ in range(3)]
        provider = self.provider("gpt-5")

        with self.assertRaises(APIError) as error:
            provider.analyze_images_prompt([("sample", self.image)], "read")

        self.assertEqual(request_failure(error.exception), ("tls_interrupted", True))
        self.assertEqual(self.post.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(2), call(8)])

    def test_rate_limit_does_not_reset_transport_retry_budget(self):
        busy = requests.Response()
        busy.status_code = 429
        busy.headers["Retry-After"] = "1"
        busy._content = b"busy"
        self.post.side_effect = [tls_eof(), busy, tls_eof(), tls_eof()]
        provider = self.provider("gpt-4o")

        with patch("providers.openai_provider.random.uniform", return_value=0.5):
            with self.assertRaises(APIError):
                provider.chat(self.messages)

        self.assertEqual(self.post.call_count, 4)
        self.assertEqual(provider.usage["rate_limits"], 1)
        self.assertEqual(self.sleep.call_args_list, [call(2), call(1.5), call(8)])

    def test_planner_waits_once_per_stage_and_does_not_replay_an_executed_tool(self):
        model = "gpt-5"
        registry = Mock()
        registry.openai_tools.return_value = self.tools
        registry.execute.return_value = "contents"
        agent = ReActToolAgent(provider=self.provider(model), registry=registry, project_root=self.root)
        agent._case = self.root
        agent._budget = StepBudget(stage="stage3_manuals")
        self.post.side_effect = [
            provider_reply(model, output=[{
                "type": "function_call",
                "call_id": "tool_1",
                "name": "read_local_file",
                "arguments": '{"path":"fixture"}',
            }]),
            tls_eof(), tls_eof(), tls_eof(),
            provider_reply(model),
            tls_eof(), tls_eof(), tls_eof(),
        ]

        self.assertEqual(agent.chat_turn("check", verbose=False)["status"], "completed")
        registry.execute.assert_called_once_with("read_local_file", {"path": "fixture"})
        self.assertEqual(self.post.call_args_list[1:5], [self.post.call_args_list[1]] * 4)
        self.assertEqual(self.post.call_args_list[4].kwargs["json"]["input"][-1]["output"], "contents")
        with self.assertRaises(APIError):
            agent.chat_turn("check again", verbose=False)
        registry.execute.assert_called_once()
        retries = [event for event in agent._budget.events if event["event"] == "planner_retry"]
        self.assertEqual([event["reason"] for event in retries], ["tls_interrupted"])
        self.assertEqual(self.sleep.call_args_list, [call(2), call(8), call(12), call(2), call(8)])

    def test_repeated_resets_near_a_completed_render_share_the_stage_retry_ceiling(self):
        agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=Mock(), project_root=self.root)
        budget = agent._budget = StepBudget(stage="stage2_reconstruction", used=25, last_completed_check=23)
        reset = requests.ConnectionError(ProtocolError("lost", ConnectionResetError(errno.ECONNRESET, "reset")))
        self.post.side_effect = [reset] * 6 + [provider_reply("gpt-5")]
        result = agent._request_plan(messages=self.messages, tools=self.tools)
        self.assertEqual(result["content"], "ok")
        self.assertEqual(self.sleep.call_args_list, [call(n) for n in (2, 8, 12, 2, 8, 45)])
        self.assertEqual([r["step"] for r in budget.events], [25, 25])
        self.assertEqual(self.post.call_args_list[3], self.post.call_args_list[6])
        self.assertIn("replace_once", self.post.call_args.kwargs["json"]["input"][-1]["content"])
        self.assertEqual(self.messages, [{"role": "user", "content": "check"}])
        budget.used, budget.last_completed_check = 31, 30
        self.post.side_effect = [tls_eof() for _ in range(6)]
        with self.assertRaises(APIError):
            agent._request_plan(messages=self.messages, tools=self.tools)
        self.assertEqual([r["step"] for r in budget.events], [25, 25, 31])
        agent.registry.execute.assert_not_called()

    def test_reset_cooldown_requires_recent_progress_and_two_transport_interruptions(self):
        for completed, failure in ((0, tls_eof()), (2, tls_eof()),
                                   (9, requests.exceptions.SSLError("certificate verify failed"))):
            with self.subTest(completed=completed):
                self.sleep.reset_mock()
                agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=Mock(), project_root=self.root)
                agent._budget = StepBudget(stage="stage2_reconstruction", used=10, last_completed_check=completed)
                self.post.side_effect = [tls_eof() for _ in range(3)] + [failure] * 3
                with self.assertRaises(APIError):
                    agent._request_plan(messages=self.messages, tools=self.tools)
                self.assertNotIn(call(45), self.sleep.call_args_list)
                self.assertEqual(len(agent._budget.events), 1)

    def test_slow_generation_requests_one_short_action_without_mutating_history(self):
        agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=Mock(), project_root=self.root)
        agent._budget = StepBudget(stage="stage3_manuals")
        self.post.side_effect = [requests.ReadTimeout(), provider_reply("gpt-5")]
        result = agent._request_plan(messages=self.messages, tools=self.tools)
        self.assertEqual(result["content"], "ok")
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.messages, [{"role": "user", "content": "check"}])
        payload = self.post.call_args.kwargs["json"]
        self.assertIn("append=true", payload["input"][-1]["content"])
        self.assertEqual(payload["input"][:-1], self.messages)
        self.assertEqual(payload["model"], "gpt-5")
        self.assertEqual(payload["reasoning"], {"effort": "high"})
        self.sleep.assert_called_once_with(12)
        self.assertEqual(agent._budget.events[-1]["reason"], "request_timeout")

    def test_incomplete_output_cannot_execute_a_tool_or_end_the_stage(self):
        item = {"type": "function_call", "call_id": "call", "name": "write_job_file",
                "arguments": '{"content":"partial"}'}
        for output, status in [([], "completed"), ([{"type": "reasoning"}], "completed"),
                               ([{**item, "status": "incomplete"}], "completed"),
                               ([item], "incomplete"), ([{**item, "arguments": ""}], "completed")]:
            with self.subTest(output=output, status=status):
                registry = Mock()
                registry.openai_tools.return_value = self.tools
                agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=registry, project_root=self.root)
                agent._budget = StepBudget(stage="stage3_manuals")
                agent._case = self.root
                first = provider_reply("gpt-5", output=output)
                first._content = json.dumps({**first.json(), "status": status}).encode()
                self.post.side_effect = [first, provider_reply("gpt-5", "recovered")]
                result = agent.chat_turn("test", verbose=False)
                registry.execute.assert_not_called()
                self.assertEqual(result["final_answer"], "recovered")
                self.assertEqual(agent.provider.usage["total"], 24)
                self.assertNotIn("append=true", repr(agent.messages))
                self.assertEqual(agent._budget.events[-1]["reason"], "empty_response")

    def test_separate_timeouts_after_successful_script_use_short_retry_with_same_stage_cap(self):
        agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=Mock(), project_root=self.root)
        budget = agent._budget = StepBudget(stage="stage2_reconstruction", used=6)
        call = lambda: agent._request_plan(messages=self.messages, tools=self.tools)
        self.post.side_effect = [requests.ReadTimeout(), provider_reply("gpt-5")]
        call()
        for used, completed in ((7, 6), (8, 7), (10, 6)):
            budget.used, budget.last_completed_check = used, completed
            self.post.side_effect = [requests.ReadTimeout()]
            with self.assertRaises(APIError):
                call()
        for used, completed in ((10, 7), (14, 11)):
            budget.used, budget.last_completed_check = used, completed
            self.post.side_effect = [requests.ReadTimeout(), provider_reply("gpt-5")]
            call()
            self.assertIn("replace_once", self.post.call_args.kwargs["json"]["input"][-1]["content"])
        budget.used, budget.last_completed_check = 20, 17
        self.post.side_effect = [requests.ReadTimeout()]
        with self.assertRaises(APIError):
            call()
        self.assertEqual([r["step"] for r in budget.events], [6, 10, 14])
        budget.start_stage("stage3_manuals")
        self.assertEqual(budget.last_completed_check, 0)

    def test_refusal_does_not_trigger_replanning(self):
        agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=Mock(), project_root=self.root)
        agent._budget = StepBudget(stage="stage3_manuals")
        self.post.return_value = provider_reply("gpt-5", output=[
            {"type": "message", "content": [{"type": "refusal", "refusal": "declined"}]}])
        with self.assertRaisesRegex(APIError, "declined"):
            agent._request_plan(messages=self.messages, tools=self.tools)
        self.post.assert_called_once()
        self.sleep.assert_not_called()

    def test_independent_interruptions_after_progress_have_a_stage_ceiling(self):
        agent = ReActToolAgent(provider=self.provider("gpt-5"), registry=Mock(), project_root=self.root)
        agent._budget = StepBudget(stage="stage3_manuals")
        self.post.side_effect = [requests.ReadTimeout(), provider_reply("gpt-5")] * 4
        for step in (1, 8, 15):
            agent._budget.used = step
            agent._request_plan(messages=self.messages, tools=self.tools)
        agent._budget.used = 22
        with self.assertRaises(APIError):
            agent._request_plan(messages=self.messages, tools=self.tools)
        self.assertEqual(self.sleep.call_args_list, [call(12)] * 3)
        self.assertEqual(self.post.call_count, 7)
