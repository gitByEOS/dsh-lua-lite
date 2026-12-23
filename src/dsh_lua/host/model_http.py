"""可取消的模型 HTTP 传输；Lua 决定何时调用和如何结算。"""

import asyncio
import hashlib
import json
import os
import ssl
from contextlib import AsyncExitStack, asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dsh_lua.api import MAX_CONTEXT, ApplicationError, Value


EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")


class ModelGatewayError(Exception):
    """只携带本地定义的安全错误码。"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def validate_endpoint(endpoint: str | None) -> None:
    if not endpoint or any(ord(char) <= 32 or char == "\\" for char in endpoint):
        raise ApplicationError("invalid_endpoint")
    try:
        url = urlsplit(endpoint)
        hostname = url.hostname
        port = url.port
    except ValueError:
        raise ApplicationError("invalid_endpoint") from None
    if not hostname or url.username is not None or url.password is not None or url.fragment or port == 0:
        raise ApplicationError("invalid_endpoint")
    if url.scheme == "http" and hostname == "localhost":
        return
    if url.scheme == "https":
        return
    try:
        if url.scheme == "http" and ip_address(hostname).is_loopback:
            return
    except ValueError:
        pass
    raise ApplicationError("invalid_endpoint")


def tls_verify(override=None):
    """默认信任库；有额外 CA 时追加，不替换。"""
    raw = override if override is not None else os.environ.get("DSH_TLS_TRUST")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return True
    if isinstance(raw, Path):
        text = str(raw)
    elif isinstance(raw, str):
        text = raw
    else:
        raise ApplicationError("invalid_tls_trust")
    if "\x00" in text:
        raise ApplicationError("invalid_tls_trust")
    try:
        path = Path(text).expanduser()
    except RuntimeError:
        raise ApplicationError("invalid_tls_trust") from None
    if not path.is_file():
        raise ApplicationError("invalid_tls_trust")
    try:
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=str(path))
    except (OSError, ssl.SSLError, ValueError):
        raise ApplicationError("invalid_tls_trust") from None
    return context


def bind_tls_trust(override=None):
    """参数覆盖环境，供同进程后续请求读取。"""
    if override is not None:
        os.environ["DSH_TLS_TRUST"] = str(Path(override))
    return tls_verify()


def tls_context():
    verify = tls_verify()
    return None if verify is True else verify


def responses_endpoint(base_url):
    validate_endpoint(base_url)
    url = urlsplit(base_url)
    if url.query:
        raise ApplicationError("invalid_endpoint")
    path = url.path.rstrip("/")
    root = path if path.endswith("/v1") else f"{path}/v1" if path else "/v1"
    return urlunsplit(url._replace(path=f"{root}/responses", query=""))


@asynccontextmanager
async def _post(client, endpoint, headers, payload):
    from httpx import ConnectError, ConnectTimeout

    url = urlsplit(endpoint)
    targets = [endpoint]
    if url.scheme == "http" and url.hostname == "localhost":
        port = f":{url.port}" if url.port is not None else ""
        targets = [urlunsplit(url._replace(netloc=host + port)) for host in ("[::1]", "127.0.0.1")]
    async with AsyncExitStack() as stack:
        for index, target in enumerate(targets):
            try:
                response = await stack.enter_async_context(client.stream(
                    "POST", target, headers=headers, json=payload, follow_redirects=False,
                ))
                break
            except (ConnectError, ConnectTimeout):
                if index == len(targets) - 1:
                    raise
        yield response


def _is_context_window_error(error):
    return isinstance(error, dict) and any(
        error.get(field) in ("context_length_exceeded", "context_window_exceeded") for field in ("code", "type")
    )


async def _http_error(response):
    raw = bytearray()
    async for chunk in response.aiter_bytes():
        if len(raw) + len(chunk) > 8192:
            return None
        raw.extend(chunk)
    try:
        packet = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return packet.get("error") if isinstance(packet, dict) else None


async def _check_response(response):
    if response.status_code in (400, 404, 413, 422):
        error = await _http_error(response)
        if response.status_code in (400, 413, 422) and _is_context_window_error(error):
            raise ModelGatewayError("context_window_exceeded")
        if response.status_code in (400, 404) and isinstance(error, dict) and error.get("code") == "model_not_found":
            raise ModelGatewayError("model_not_found")
    response.raise_for_status()
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "text/event-stream" or response.headers.get("content-encoding", "identity") != "identity":
        raise ValueError("模型响应不是未压缩的事件流")


async def _server_events(response):
    buffer = bytearray()
    data = []
    size = 0
    async for block in response.aiter_bytes(chunk_size=None):
        for index, line in enumerate(block.split(b"\n")):
            if index:
                if buffer.endswith(b"\r"):
                    del buffer[-1:]
                if not buffer:
                    if data:
                        yield b"\n".join(data).decode("utf-8")
                        data.clear()
                        size = 0
                elif buffer.startswith(b"data:"):
                    value = bytes(buffer[5:])
                    if value.startswith(b" "):
                        value = value[1:]
                    size += len(value) + 1
                    if size > 2 * 1024 * 1024:
                        raise ValueError("模型事件超出限制")
                    data.append(value)
                buffer.clear()
            if len(buffer) + len(line) > 2 * 1024 * 1024:
                raise ValueError("模型事件超出限制")
            buffer.extend(line)


def _message_content(item):
    images = item.get("images")
    if not images:
        return item.get("text")
    content = [{"type": "input_text", "text": item.get("text") or "图片工具结果"}]
    for image in images:
        content.append({"type": "input_image", "image_url": f"data:{image['media_type']};base64,{image['data']}"})
    return content


def _function(item):
    return {"name": item["name"], "description": item["description"], "parameters": item["input_schema"]}


def _with_tool_images(messages):
    pictures = []
    for item in messages:
        if item["role"] != "tool" and pictures:
            yield from pictures
            pictures = []
        yield item
        if item["role"] == "tool" and item.get("images"):
            pictures.append({"role": "user", "text": "图片工具结果：" + item["tool_call_id"], "images": item["images"]})
    yield from pictures


def _response_input(messages):
    for item in _with_tool_images(messages):
        if item["role"] == "tool":
            yield {"type": "function_call_output", "call_id": item["tool_call_id"],
                   "output": json.dumps(item["result"], ensure_ascii=False, allow_nan=False)}
        elif "provider_items" in item:
            yield from item["provider_items"]
        elif "tool_calls" in item:
            if item["text"]:
                yield {"role": "assistant", "content": item["text"]}
            for call in item["tool_calls"]:
                yield {"type": "function_call", "call_id": call["id"], "name": call["name"], "arguments": call["raw"]}
        else:
            yield {"role": item["role"], "content": _message_content(item)}


def _delegation_hints(request):
    """记录子代理模型指定透传字段，暂不用于路由。"""
    return {key: request[key] for key in ("provider", "model", "reasoning_effort") if key in request}


def _conversation_id(request):
    """同一会话钉住一个缓存键；压缩不占用对话那条键。"""
    value = request.get("session_id")
    if type(value) is not str or not 1 <= len(value) <= 200 or any(ord(char) <= 32 for char in value):
        return None
    if request.get("purpose") == "compaction":
        return value + ":compaction"
    return value


def _outbound_headers(headers, request):
    outbound = dict(headers)
    if key := _conversation_id(request):
        outbound["x-conversation-id"] = key
    return outbound


def _responses_request(request, model, effort):
    if "max_output_tokens" in request:
        limit = request["max_output_tokens"]
        if type(limit) is not int or not 1 <= limit <= MAX_CONTEXT:
            raise ApplicationError("invalid_max_output_tokens")
    reasoning = {"context": "all_turns", "summary": "auto"}
    if effort is not None:
        reasoning["effort"] = effort
    payload = {"model": model, "input": list(_response_input(request["messages"])), "stream": True,
               "store": False, "parallel_tool_calls": False, "reasoning": reasoning,
               "include": ["reasoning.encrypted_content"]}
    if "max_output_tokens" in request:
        payload["max_output_tokens"] = request["max_output_tokens"]
    if request.get("tools"):
        payload["tools"] = [{"type": "function", **_function(item), "strict": False} for item in request["tools"]]
    if key := _conversation_id(request):
        payload["prompt_cache_key"] = key
    return payload


def _cache_identity(payload, outbound):
    """公开哈希和路由状态有无。不包含键、前缀或状态原文。"""
    encoded = json.dumps(payload["input"], ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    identity = {
        "prefix_hash": hashlib.sha256(encoded).hexdigest(),
        "routing_state": "x-codex-turn-state" in outbound,
    }
    key = payload.get("prompt_cache_key")
    if isinstance(key, str):
        identity["cache_key_hash"] = hashlib.sha256(key.encode()).hexdigest()
    return identity


def _response_completion(response):
    if response["status"] != "completed":
        raise ModelGatewayError("model_response_incomplete")
    items = response["output"]
    if not isinstance(items, list) or len(items) > 64:
        raise ValueError("模型输出项超限")
    calls, text = [], []
    for item in items:
        match item["type"]:
            case "function_call":
                raw = item["arguments"]
                if type(raw) is not str or item.get("status", "completed") != "completed":
                    raise ValueError("模型工具参数未完整结束")
                try:
                    arguments = json.loads(raw)
                except (ValueError, RecursionError):
                    arguments = None
                calls.append({"id": item["call_id"], "name": item["name"], "arguments": arguments, "raw": raw})
            case "message":
                for part in item["content"]:
                    if part["type"] != "output_text" or type(part["text"]) is not str:
                        raise ModelGatewayError("model_response_incomplete")
                    text.append(part["text"])
            case "reasoning":
                pass
            case _:
                raise ValueError("模型返回了未支持的输出项")
    batch = {"kind": "tool_calls", "calls": calls, "provider_items": items} if calls else None
    return "".join(text), batch


def _event_error(packet):
    if packet["type"] == "error":
        return packet.get("error", packet)
    response = packet.get("response")
    return response.get("error") if isinstance(response, dict) else None


def _summary_text(items):
    """只取供应商标明的可读摘要。密文不进入预览。"""
    parts = []
    if not isinstance(items, list):
        return ""
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "reasoning":
            continue
        summary = item.get("summary") or []
        if not isinstance(summary, list):
            continue
        for part in summary:
            if isinstance(part, dict) and part.get("type") == "summary_text" and isinstance(part.get("text"), str):
                parts.append(part["text"])
    return "".join(parts)


def _grow_thinking(parts, index, delta):
    if type(index) is not int or not 0 <= index < 32:
        raise ValueError("思考摘要序号无效")
    if type(delta) is not str:
        raise ValueError("思考摘要必须是文本")
    while len(parts) <= index:
        parts.append("")
    parts[index] += delta
    text = "".join(parts)
    if len(text.encode("utf-8")) > 1024 * 1024 or sum(len(part) for part in parts) > 1024 * 1024:
        raise ValueError("思考摘要超限")
    return text


def _public_usage(response):
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return None
    fields = ("input_tokens", "output_tokens", "total_tokens")
    if any(type(usage.get(key)) is not int or not 0 <= usage[key] <= MAX_CONTEXT for key in fields):
        return None
    if usage["total_tokens"] < max(usage["input_tokens"], usage["output_tokens"]):
        return None
    result = {key: usage[key] for key in fields}
    result["input_includes_cache"] = True
    details = usage.get("input_tokens_details")
    if isinstance(details, dict) and "cached_tokens" in details:
        cached = details["cached_tokens"]
        if type(cached) is not int or not 0 <= cached <= usage["input_tokens"]:
            return None
        result["cache_read_input_tokens"] = cached
    return result


async def _stream_responses(response):
    deltas, size = [], 0
    thinking_parts, thinking = [], ""
    async for event in _server_events(response):
        if event == "[DONE]":
            break
        packet = json.loads(event)
        kind = packet["type"]
        if kind == "response.reasoning_summary_text.delta":
            if not packet.get("delta"):
                continue
            thinking = _grow_thinking(thinking_parts, packet.get("summary_index", 0), packet["delta"])
            yield {"kind": "thinking", "text": thinking}
        elif kind == "response.output_text.delta":
            text = packet["delta"]
            if type(text) is not str:
                raise ValueError("模型正文必须是文本")
            if text:
                size += len(text.encode("utf-8"))
                if size > 1024 * 1024 or len(deltas) == 4096:
                    raise ValueError("模型正文增量超限")
                deltas.append(text)
                yield text
        elif kind == "response.completed":
            body = packet["response"]
            summary = _summary_text(body.get("output"))
            if summary and summary != thinking:
                thinking = summary
                yield {"kind": "thinking", "text": thinking}
            text, batch = _response_completion(body)
            prefix = "".join(deltas)
            if not text.startswith(prefix):
                raise ModelGatewayError("model_response_incomplete")
            if suffix := text[len(prefix):]:
                yield suffix
            if usage := _public_usage(packet["response"]):
                yield {"kind": "model_usage", "usage": usage}
            if batch is not None:
                yield batch
            return
        elif kind == "response.incomplete":
            # 撞 max_output_tokens 是截断式完成：保留已流式文本，丢弃不完整工具调用；
            # 其它原因（content_filter 等）仍按异常处理。
            body = packet.get("response")
            details = body.get("incomplete_details") if isinstance(body, dict) else None
            if isinstance(details, dict) and details.get("reason") == "max_output_tokens":
                yield {"kind": "max_tokens"}
                return
            if _is_context_window_error(_event_error(packet)):
                raise ModelGatewayError("context_window_exceeded")
            raise ModelGatewayError("model_response_incomplete")
        elif kind in ("response.failed", "error"):
            if _is_context_window_error(_event_error(packet)):
                raise ModelGatewayError("context_window_exceeded")
            raise ModelGatewayError("model_response_incomplete")
    # 流未到终止事件就结束：传输中断。对齐上游 TRANSPORT，保留有内容的文本。
    if "".join(deltas).strip():
        yield {"kind": "interrupted"}
        return
    raise ModelGatewayError("model_response_incomplete")


def model_client_timeout():
    """连接保持短超时；流式读取允许推理间隙，避免静默三十秒被当成传输失败。"""
    from httpx import Timeout
    return Timeout(connect=10.0, read=180.0, write=30.0, pool=10.0)


def _chosen_model(transport, request, model, effort):
    """会话选择写在这次请求上。没有选择时才用传输上的启动模型。"""
    if isinstance(request, dict) and request.get("session_route") is True:
        chosen = request.get("model")
        if isinstance(chosen, str) and chosen.strip():
            model = chosen
        if "reasoning_effort" in request and request.get("reasoning_effort") in EFFORTS:
            effort = request["reasoning_effort"]
        return model, effort
    options = transport.request_options if isinstance(getattr(transport, "request_options", None), dict) else {}
    chosen = options.get("model")
    if not isinstance(chosen, str) or not chosen.strip():
        chosen = model
    chosen_effort = options["effort"] if "effort" in options else effort
    if chosen_effort is not None and chosen_effort not in EFFORTS:
        chosen_effort = effort
    return chosen, chosen_effort


def make_transport(client, endpoint: str, model: str, api_key: str | None, *, effort: str | None = None):
    validate_endpoint(endpoint)
    if effort is not None and effort not in EFFORTS:
        raise ApplicationError("invalid_effort")
    headers = {"Accept": "text/event-stream", "Accept-Encoding": "identity"}
    if api_key:
        if not api_key.isascii() or not api_key.isprintable() or any(char.isspace() for char in api_key):
            raise ApplicationError("invalid_auth_token")
        headers["Authorization"] = f"Bearer {api_key}"

    routing_states = {}

    async def transport(request: dict[str, Value]):
        hints = _delegation_hints(request)
        if hints:
            transport.delegation_hints = hints
        outbound = _outbound_headers(headers, request)
        conversation = _conversation_id(request)
        turn_id = request.get("turn_id")
        is_routing_scope = conversation is not None and type(turn_id) is str and 1 <= len(turn_id) <= 200 and all(
            32 < ord(char) < 127 for char in turn_id)
        if is_routing_scope:
            if conversation not in routing_states or routing_states[conversation][0] != turn_id:
                routing_states[conversation] = (turn_id, None)
            if state := routing_states[conversation][1]:
                outbound["x-codex-turn-state"] = state
        payload = _responses_request(request, *_chosen_model(transport, request, model, effort))
        yield {"kind": "model_identity", **_cache_identity(payload, outbound)}
        for attempt in range(3):
            async with _post(client, endpoint, outbound, payload) as response:
                if response.status_code == 503 and attempt < 2:
                    error = await _http_error(response)
                    if isinstance(error, dict) and error.get("code") == "account_temporarily_unavailable":
                        await asyncio.sleep(1)
                        continue
                await _check_response(response)
                state = response.headers.get("x-codex-turn-state")
                if state is not None and (not 1 <= len(state) <= 16384 or any(not 32 < ord(char) < 127 for char in state)):
                    raise ModelGatewayError("model_routing_state_invalid")
                if is_routing_scope and state is not None and routing_states[conversation] == (turn_id, None):
                    routing_states[conversation] = (turn_id, state)
                async for event in _stream_responses(response):
                    yield event
                return

    transport.request_options = {"model": model, **({"effort": effort} if effort is not None else {})}
    transport.delegation_hints = None
    return transport
