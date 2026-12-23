import json
import ssl
import unittest
from itertools import product
from pathlib import Path

import httpx
import pytest

from dsh_lua.api import ApplicationError
from dsh_lua.channels.cli import _parser
from dsh_lua.host.model_http import (
    ModelGatewayError, bind_tls_trust, make_transport, model_client_timeout, responses_endpoint, tls_verify,
)


class ModelTimeoutTest(unittest.TestCase):
    def test_read_timeout_covers_a_reasoning_gap(self):
        timeout = model_client_timeout()
        self.assertEqual(timeout.connect, 10)
        self.assertEqual(timeout.read, 180)
        self.assertLess(timeout.connect, timeout.read)


class ResponsesEndpointTest(unittest.TestCase):
    def test_joins_origin_and_existing_v1(self):
        origin = "http://127.0.0.1:11434"
        self.assertEqual(responses_endpoint(origin), origin + "/v1/responses")
        self.assertEqual(responses_endpoint(origin + "/v1"), origin + "/v1/responses")
        self.assertEqual(responses_endpoint(origin + "/v1/"), origin + "/v1/responses")
        self.assertEqual(responses_endpoint(origin + "/anthropic"), origin + "/anthropic/v1/responses")

    def test_rejects_query_and_non_loopback_http(self):
        with self.assertRaises(ApplicationError) as query:
            responses_endpoint("http://127.0.0.1:11434?x=1")
        self.assertEqual(query.exception.code, "invalid_endpoint")
        with self.assertRaises(ApplicationError) as remote:
            responses_endpoint("http://example.invalid")
        self.assertEqual(remote.exception.code, "invalid_endpoint")
        with self.assertRaises(ApplicationError) as missing:
            responses_endpoint(None)
        self.assertEqual(missing.exception.code, "invalid_endpoint")


class ChunkedBody(httpx.AsyncByteStream):
    """记录分块读取，验证错误体超限后立即停止。"""

    def __init__(self, chunks):
        self.chunks = chunks
        self.read_count = 0
        self.is_closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk

    async def aclose(self):
        self.is_closed = True


def event_response(*packets):
    content = "".join("data: " + json.dumps(packet) + "\n\n" for packet in packets)
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=content)


def completed_packet():
    return {"type": "response.completed", "response": {"status": "completed", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "完成"}]},
    ]}}


class ModelHTTPTest(unittest.IsolatedAsyncioTestCase):
    async def test_ac_cl_039(self):
        requests = []
        states = ["parent-state", "child-state", "replacement", None, "compact-state", None, None, "new-turn-state", None]

        def handle(request):
            requests.append(request)
            response = event_response(completed_packet())
            state = states[len(requests) - 1]
            if state is not None:
                response.headers["x-codex-turn-state"] = state
            return response

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "test-model", None)
            cases = [
                ("parent", "turn", "conversation", None),
                ("child", "turn", "conversation", None),
                ("parent", "turn", "conversation", "parent-state"),
                ("parent", "turn", "conversation", "parent-state"),
                ("parent", "turn", "compaction", None),
                ("parent", "turn", "conversation", "parent-state"),
                ("parent", "turn", "compaction", "compact-state"),
                ("parent", "next-turn", "conversation", None),
                ("parent", "next-turn", "conversation", "new-turn-state"),
            ]
            for session_id, turn_id, purpose, expected in cases:
                events = [event async for event in transport({
                    "messages": [{"role": "user", "text": "问题"}],
                    "session_id": session_id, "turn_id": turn_id, "purpose": purpose,
                })]
                self.assertEqual(requests[-1].headers.get("x-codex-turn-state"), expected)
                self.assertEqual(events[0]["kind"], "model_identity")
                self.assertIs(events[0]["routing_state"], expected is not None)
                self.assertEqual(events[1:], ["完成"])
                self.assertNotIn("state", requests[-1].content.decode())

    async def test_send_uses_the_model_currently_on_the_transport(self):
        bodies = []

        def handle(request):
            bodies.append(json.loads(request.content))
            return event_response(completed_packet())

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "startup-model", None, effort="low")
            transport.request_options = {"model": "session-model", "effort": "high"}
            events = [event async for event in transport({"messages": [{"role": "user", "text": "问题"}]})]
            transport.request_options = {"model": "  ", "effort": "nope"}
            [event async for event in transport({"messages": [{"role": "user", "text": "问题"}]})]
            [event async for event in transport({
                "messages": [{"role": "user", "text": "问题"}],
                "session_id": "root", "session_route": True, "model": "session-model", "reasoning_effort": "medium",
            })]
        self.assertEqual(events[-1], "完成")
        self.assertEqual(bodies[0]["model"], "session-model")
        self.assertEqual(bodies[0]["reasoning"]["effort"], "high")
        self.assertEqual(bodies[1]["model"], "startup-model")
        self.assertEqual(bodies[1]["reasoning"]["effort"], "low")
        self.assertEqual(bodies[2]["model"], "session-model")
        self.assertEqual(bodies[2]["reasoning"]["effort"], "medium")
        self.assertEqual(bodies[2]["prompt_cache_key"], "root")

    async def test_routing_state_requires_identity_and_does_not_capture_http_errors(self):
        requests = []
        replies = [200, 200, 200, 200, 500, 200, 200]

        def handle(request):
            requests.append(request)
            status = replies[len(requests) - 1]
            response = event_response(completed_packet()) if status == 200 else httpx.Response(500)
            response.headers["x-codex-turn-state"] = "opaque-state"
            return response

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "test-model", None)
            for identity in ({"session_id": "session"}, {"session_id": "session"},
                             {"turn_id": "turn"}, {"turn_id": "turn"}):
                events = [event async for event in transport({"messages": [], **identity})]
                self.assertEqual(events[0]["kind"], "model_identity")
                self.assertIs(events[0]["routing_state"], False)
                if "session_id" in identity:
                    self.assertIn("cache_key_hash", events[0])
                else:
                    self.assertNotIn("cache_key_hash", events[0])
                self.assertEqual(events[1:], ["完成"])
                self.assertNotIn("x-codex-turn-state", requests[-1].headers)
            request = {"messages": [], "session_id": "session", "turn_id": "turn"}
            with self.assertRaises(httpx.HTTPStatusError):
                self.assertEqual([event async for event in transport(request)], ["完成"])
            plain = [event async for event in transport(request)]
            self.assertIs(plain[0]["routing_state"], False)
            self.assertEqual(plain[1:], ["完成"])
            self.assertNotIn("x-codex-turn-state", requests[-1].headers)
            followed = [event async for event in transport(request)]
            self.assertIs(followed[0]["routing_state"], True)
            self.assertEqual(followed[1:], ["完成"])
            self.assertEqual(requests[-1].headers["x-codex-turn-state"], "opaque-state")

    async def test_invalid_routing_state_is_rejected(self):
        for state in ("", "two words", "x" * 16385, "bad\tvalue"):
            with self.subTest(state=state[:20]):
                response = event_response(completed_packet())
                response.headers["x-codex-turn-state"] = state
                with self.assertRaises(ModelGatewayError):
                    await self.run_response(response, session_id="session", turn_id="turn")

    async def run_response(self, response, **options):
        self.requests = []

        def handle(request):
            self.requests.append(json.loads(request.content))
            return response

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "test-model", None)
            return [event async for event in transport({"messages": [{"role": "user", "text": "问题"}], **options})]

    async def test_http_context_errors_use_explicit_code_or_type_whitelist(self):
        cases = product((400, 413, 422), ("code", "type"), ("context_length_exceeded", "context_window_exceeded"))
        for status, field, code in cases:
            with self.subTest(status=status, field=field, code=code):
                response = httpx.Response(status, json={"error": {field: code}})
                with self.assertRaises(ModelGatewayError) as raised:
                    await self.run_response(response)
                self.assertEqual(raised.exception.code, "context_window_exceeded")

    async def test_busy_seat_retries_then_streams(self):
        responses = [
            httpx.Response(503, json={"error": {"code": "account_temporarily_unavailable"}}),
            event_response(completed_packet()),
        ]

        def handle(request):
            return responses.pop(0)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "test-model", None)
            events = [event async for event in transport({"messages": [{"role": "user", "text": "问题"}]})]
        self.assertEqual(events[1:], ["完成"])
        self.assertEqual(responses, [])

    async def test_http_context_errors_require_selected_status(self):
        for status in (401, 403, 404, 408, 429, 500, 503):
            with self.subTest(status=status):
                response = httpx.Response(status, json={"error": {"code": "context_length_exceeded"}})
                with self.assertRaises(httpx.HTTPStatusError) as raised:
                    await self.run_response(response)
                self.assertEqual(raised.exception.response.status_code, status)

    async def test_http_other_errors_do_not_become_context_errors(self):
        errors = (
            {"code": "max_output_tokens"}, {"type": "max_output_tokens"},
            {"message": "context_length_exceeded"},
            {"code": "context_length_exceeded "}, {"type": "CONTEXT_LENGTH_EXCEEDED"},
            {"code": ["context_length_exceeded"]}, {"type": {"code": "context_length_exceeded"}},
            {"code": "invalid_request_error"}, {"code": True}, None, [], "context_length_exceeded",
        )
        for status, error in product((400, 413, 422), errors):
            with self.subTest(status=status, error=error):
                with self.assertRaises(httpx.HTTPStatusError):
                    await self.run_response(httpx.Response(status, json={"error": error}))

    async def test_http_model_not_found_is_preserved(self):
        for status in (400, 404):
            with self.subTest(status=status):
                with self.assertRaises(ModelGatewayError) as raised:
                    await self.run_response(httpx.Response(status, json={"error": {"code": "model_not_found"}}))
                self.assertEqual(raised.exception.code, "model_not_found")

    async def test_http_context_error_accepts_complete_body_at_byte_limit(self):
        raw = json.dumps({"error": {"type": "context_window_exceeded", "message": "超窗"}},
                         ensure_ascii=False).encode("utf-8").ljust(8192, b" ")
        body = ChunkedBody([raw[index:index + 257] for index in range(0, len(raw), 257)])
        with self.assertRaises(ModelGatewayError) as raised:
            await self.run_response(httpx.Response(422, stream=body))
        self.assertEqual(raised.exception.code, "context_window_exceeded")
        self.assertTrue(body.is_closed)

    async def test_http_oversized_error_stops_without_parsing_valid_prefix(self):
        raw = json.dumps({"error": {"code": "context_length_exceeded"}}).encode().ljust(8192, b" ")
        body = ChunkedBody([raw[:4096], raw[4096:], b" ", b"unread"])
        with self.assertRaises(httpx.HTTPStatusError):
            await self.run_response(httpx.Response(413, stream=body))
        self.assertEqual(body.read_count, 3)
        self.assertTrue(body.is_closed)

    async def test_http_invalid_error_json_remains_http_error(self):
        bodies = (b"", b"not json", b"{\"error\":", b"\xff", b"[" * 1100 + b"]" * 1100,
                  b"null", b"[]", b"42", b'{"code":"context_length_exceeded"}')
        for raw in bodies:
            with self.subTest(raw=raw[:40]):
                with self.assertRaises(httpx.HTTPStatusError):
                    await self.run_response(httpx.Response(400, content=raw))

    async def test_sse_response_errors_use_nested_error_whitelist(self):
        cases = product(("response.failed", "response.incomplete"), ("code", "type"),
                        ("context_length_exceeded", "context_window_exceeded"))
        for kind, field, code in cases:
            with self.subTest(kind=kind, field=field, code=code):
                packet = {"type": kind, "response": {"error": {field: code}}}
                with self.assertRaises(ModelGatewayError) as raised:
                    await self.run_response(event_response(packet))
                self.assertEqual(raised.exception.code, "context_window_exceeded")

    async def test_sse_error_events_use_code_or_error_object_whitelist(self):
        cases = [error for code in ("context_length_exceeded", "context_window_exceeded")
                 for error in ({"code": code}, {"error": {"code": code}}, {"error": {"type": code}})]
        for error in cases:
            with self.subTest(error=error):
                with self.assertRaises(ModelGatewayError) as raised:
                    await self.run_response(event_response({"type": "error", **error}))
                self.assertEqual(raised.exception.code, "context_window_exceeded")

    async def test_sse_other_errors_remain_incomplete(self):
        errors = ({"code": "max_output_tokens"}, {"code": "model_not_found"},
                  {"message": "context_length_exceeded"}, {"code": "context_length_exceeded "},
                  {"code": ["context_length_exceeded"]}, {"type": {"code": "context_length_exceeded"}},
                  None, [], "context_length_exceeded")
        for kind, error in product(("response.failed", "response.incomplete", "error"), errors):
            with self.subTest(kind=kind, error=error):
                packet = {"type": kind, "error": error} if kind == "error" else {
                    "type": kind, "response": {"error": error},
                }
                with self.assertRaises(ModelGatewayError) as raised:
                    await self.run_response(event_response(packet))
                self.assertEqual(raised.exception.code, "model_response_incomplete")

    async def test_sse_incomplete_details_and_wrong_error_path_do_not_trigger_context_error(self):
        packets = (
            {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "context_length_exceeded"}}},
            {"type": "response.failed", "error": {"code": "context_length_exceeded"}},
            {"type": "response.failed", "response": {"code": "context_length_exceeded"}},
            {"type": "response.failed"}, {"type": "response.incomplete", "response": None},
            {"type": "error", "message": "context_length_exceeded"},
        )
        for packet in packets:
            with self.subTest(packet=packet):
                with self.assertRaises(ModelGatewayError) as raised:
                    await self.run_response(event_response(packet))
                self.assertEqual(raised.exception.code, "model_response_incomplete")

    async def test_sse_max_output_tokens_finishes_with_partial_text(self):
        events = await self.run_response(event_response(
            {"type": "response.output_text.delta", "delta": "截断前"},
            {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}},
        ))
        self.assertEqual([event for event in events if isinstance(event, str)], ["截断前"])
        self.assertEqual(events[-1], {"kind": "max_tokens"})

    async def test_sse_incomplete_without_max_output_tokens_reason_still_fails(self):
        with self.assertRaises(ModelGatewayError) as raised:
            await self.run_response(event_response(
                {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "content_filter"}}},
            ))
        self.assertEqual(raised.exception.code, "model_response_incomplete")

    async def test_incomplete_completion_and_missing_terminal_event_are_preserved(self):
        with self.assertRaises(ModelGatewayError) as raised:
            await self.run_response(event_response(
                {"type": "response.completed", "response": {"status": "incomplete", "output": []}}))
        self.assertEqual(raised.exception.code, "model_response_incomplete")

    async def test_ac_cl_044(self):
        events = await self.run_response(event_response(
            {"type": "response.reasoning_summary_text.delta", "summary_index": 0, "delta": "先看"},
            {"type": "response.reasoning_summary_text.delta", "summary_index": 0, "delta": "目录"},
            {"type": "response.output_text.delta", "delta": "正文"},
            {"type": "response.completed", "response": {"status": "completed", "output": [
                {"type": "reasoning", "summary": [{"type": "summary_text", "text": "先看目录"}],
                 "encrypted_content": "opaque-secret"},
                {"type": "message", "content": [{"type": "output_text", "text": "正文"}]},
            ]}},
        ))
        self.assertEqual(self.requests[0]["reasoning"]["summary"], "auto")
        self.assertEqual(self.requests[0]["include"], ["reasoning.encrypted_content"])
        self.assertEqual(events[0]["kind"], "model_identity")
        thinking = [event for event in events if isinstance(event, dict) and event.get("kind") == "thinking"]
        self.assertEqual([event["text"] for event in thinking], ["先看", "先看目录"])
        self.assertEqual([event for event in events if isinstance(event, str)], ["正文"])
        self.assertNotIn("opaque-secret", json.dumps(thinking, ensure_ascii=False))

    async def test_sse_stream_truncated_mid_text_signals_interrupted(self):
        events = await self.run_response(event_response(
            {"type": "response.output_text.delta", "delta": "未完成"},
        ))
        self.assertEqual([event for event in events if isinstance(event, str)], ["未完成"])
        self.assertEqual(events[-1], {"kind": "interrupted"})

    async def test_sse_empty_truncated_stream_still_fails(self):
        with self.assertRaises(ModelGatewayError) as raised:
            await self.run_response(event_response())
        self.assertEqual(raised.exception.code, "model_response_incomplete")

    async def test_output_tokens_are_omitted_unless_explicitly_requested(self):
        self.assertEqual((await self.run_response(event_response(completed_packet())))[1:], ["完成"])
        self.assertNotIn("max_output_tokens", self.requests[0])

    async def test_explicit_output_tokens_are_sent_unchanged(self):
        for value in (1, 8192, 2**63 - 1):
            with self.subTest(value=value):
                self.assertEqual((await self.run_response(event_response(completed_packet()), max_output_tokens=value))[1:],
                                 ["完成"])
                self.assertEqual(self.requests[0]["max_output_tokens"], value)

    async def test_invalid_output_tokens_are_rejected_before_http_request(self):
        for value in (None, True, False, 0, -1, 1.0, "1", [], {}, 2**63, float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(ApplicationError) as raised:
                    await self.run_response(event_response(completed_packet()), max_output_tokens=value)
                self.assertEqual(raised.exception.code, "invalid_max_output_tokens")
                self.assertEqual(self.requests, [])


def test_ac_cl_038():
    from dsh_lua.host.model_http import _conversation_id, _outbound_headers, _responses_request

    messages = [{"role": "user", "text": "看报错"}]
    dialogue = _responses_request(
        {"messages": messages, "session_id": "abc123", "purpose": "conversation"}, "model", None)
    assert dialogue["prompt_cache_key"] == "abc123"
    assert _outbound_headers({"Accept": "text/event-stream"}, {"session_id": "abc123"})["x-conversation-id"] == "abc123"
    compact = _responses_request(
        {"messages": messages, "session_id": "abc123", "purpose": "compaction"}, "model", None)
    assert compact["prompt_cache_key"] == "abc123:compaction"
    plain = _responses_request({"messages": messages}, "model", None)
    assert "prompt_cache_key" not in plain
    assert "x-conversation-id" not in _outbound_headers({}, {"session_id": "bad\nid"})
    assert _conversation_id({"session_id": ""}) is None


def _write_self_signed(directory):
    import subprocess
    cert = directory / "cert.pem"
    key = directory / "key.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", str(key),
        "-out", str(cert), "-days", "1", "-nodes", "-subj", "/CN=127.0.0.1",
        "-addext", "subjectAltName=IP:127.0.0.1",
    ], check=True, capture_output=True)
    return cert, key


def _serve_https(handler, cert, key):
    from http.server import ThreadingHTTPServer
    import threading
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_ac_cl_047(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler

    monkeypatch.delenv("DSH_TLS_TRUST", raising=False)
    assert tls_verify() is True
    with pytest.raises(ApplicationError) as missing:
        tls_verify(tmp_path / "missing.pem")
    assert missing.value.code == "invalid_tls_trust"

    cert, key = _write_self_signed(tmp_path)

    class Ok(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

    server, thread = _serve_https(Ok, cert, key)
    url = f"https://127.0.0.1:{server.server_port}/"
    try:
        with pytest.raises(httpx.ConnectError):
            httpx.get(url, trust_env=False, timeout=2)
        verify = tls_verify(cert)
        assert verify is not True
        default = ssl.create_default_context()
        assert len(verify.get_ca_certs()) >= len(default.get_ca_certs())
        assert httpx.get(url, verify=verify, trust_env=False, timeout=2).text == "ok"
        monkeypatch.setenv("DSH_TLS_TRUST", str(tmp_path / "missing.pem"))
        bind_tls_trust(cert)
        assert tls_verify() is not True
        args = _parser().parse_args([
            "run", "--workspace", str(tmp_path), "--tls-trust", str(cert), "你好",
        ])
        assert args.tls_trust == Path(cert)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
