"""使用真实发布入口采集单轮文本，不接受清单指定的命令或轨迹。"""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
from urllib.parse import urlsplit


BEHAVIOR = "single_text_turn"
MODEL = "deepseek-v4-flash"
PROMPT = "双端验收：请回复验收通过"
REPLY = "验收通过"


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def model_events(protocol):
    if protocol == "/v1/responses":
        packet = {"type": "response.completed", "response": {"status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": REPLY}]},
        ]}}
        return b"data: " + json_bytes(packet) + b"\n\n"
    events = [
        {"type": "message_start", "message": {"id": "fixture", "model": MODEL,
                                                  "usage": {"input_tokens": 12, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": REPLY}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ]
    return b"".join(b"event: " + event["type"].encode() + b"\ndata: " + json_bytes(event) + b"\n\n" for event in events)


def user_prompts(messages):
    for message in messages:
        if message["role"] != "user":
            continue
        content = message["content"]
        if isinstance(content, str):
            yield content
        else:
            yield from (block["text"] for block in content if block["type"] == "text")


def text_blocks(blocks):
    if not blocks or any(block["type"] != "text" for block in blocks):
        raise ValueError("文本切片不接受非文本消息")
    return "".join(block["text"] for block in blocks)


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        try:
            self.send_model_response()
        except (KeyError, TypeError, ValueError) as error:
            self.server.errors.append(str(error))
            self.send_error(400)

    def send_model_response(self):
        protocol = urlsplit(self.path).path
        if protocol not in ("/v1/messages", "/v1/responses"):
            raise ValueError("未知回环协议")
        length = int(self.headers["Content-Length"])
        if not 0 < length <= 1024 * 1024:
            raise ValueError("回环模型输入超出限制")
        request = json.loads(self.rfile.read(length))
        messages = request["messages"] if protocol == "/v1/messages" else request["input"]
        if (request["model"] != MODEL or request["stream"] is not True
                or sum(text == PROMPT for text in user_prompts(messages)) != 1):
            raise ValueError("发布入口未请求约定的回环输入")
        self.server.requests.append(protocol)
        output = model_events(protocol)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(output)))
        self.end_headers()
        self.wfile.write(output)


def upstream_events(result):
    events = []
    for event in result["events"]:
        kind, data = event["type"], event["data"]
        if kind == "user/message" and data["source"]["kind"] == "user":
            events.append({"kind": "input", "text": text_blocks(data["content"])})
        elif kind == "assistant/message":
            events.append({"kind": "assistant", "text": text_blocks(data["message"]["content"])})
        elif kind == "turn/end":
            if data["reason"]["kind"] != "completed":
                raise ValueError("上游未成功结算文本轮次")
            events.append({"kind": "terminal", "state": "succeeded", "code": None})
        elif kind.startswith(("tool/", "approval/")):
            raise ValueError("上游出现工具或审批事件，超出文本验收范围")
    if result["finishReason"] != "completed" or result["finalResponse"] != REPLY:
        raise ValueError("上游 SDK 结果与约定答复不一致")
    return events


def local_events(frames):
    if not frames or any(frame["version"] != 1 for frame in frames):
        raise ValueError("本地未输出版本化帧")
    if frames[0]["kind"] != "accepted" or [frame["kind"] for frame in frames].count("result") != 1:
        raise ValueError("本地缺唯一接纳与结果边界")
    result = frames[-1]
    if (result["kind"], result["state"], result["code"], result["text"]) != ("result", "succeeded", None, REPLY):
        raise ValueError("本地未成功结算约定答复")
    identity = tuple(frames[0][key] for key in ("session_id", "turn_id"))
    events = []
    previous = frames[0]["event_id"]
    for frame in frames[1:]:
        kind = frame["kind"]
        payload = frame["event"] if kind == "event" else frame
        if tuple(payload[key] for key in ("session_id", "turn_id")) != identity:
            raise ValueError("本地轨迹混入其他轮次")
        if kind in ("preview", "result"):
            continue
        if kind != "event" or payload["event_id"] <= previous:
            raise ValueError("本地公开事实未按序输出")
        previous = payload["event_id"]
        match payload["kind"]:
            case "input" | "assistant":
                events.append({"kind": payload["kind"], "text": payload["text"]})
            case "terminal":
                events.append({"kind": "terminal", "state": payload["state"], "code": payload["code"]})
            case "model_input":
                continue
            case "step_start" if payload.get("step") == 1:
                continue
            case "model_output" if payload.get("state") == "succeeded" and payload.get("output_kind") == "text":
                continue
            case "step_end" if payload.get("step") == 1 and payload.get("state") == "succeeded":
                continue
            case "permission" if (payload["operation"], payload["decision"]) == ("model", "allow"):
                continue
            case _:
                raise ValueError("本地出现文本验收未纳入的事实")
    return events


def expected_events():
    return [{"kind": "input", "text": PROMPT}, {"kind": "assistant", "text": REPLY},
            {"kind": "terminal", "state": "succeeded", "code": None}]


def run_entry(command, workspace, environment):
    result = subprocess.run(command, cwd=workspace, env=environment, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=45, check=False)
    if result.returncode:
        diagnostic = result.stderr.decode(errors="replace")[-2000:].strip()
        raise ValueError(f"发布入口退出 {result.returncode}：{diagnostic}")
    return result.stdout


def capture(build, node, executable):
    """操作员显式选择已验证来源的构建件；固定两端参数与回环模型。"""
    build, node, executable = (path.resolve(strict=True) for path in (build, node, executable))
    observer = Path(__file__).with_name("upstream_observe.mjs").resolve()
    for path in (build / "apps/cli/lib/bin.js", build / "packages/sdk/client/lib/index.js", node, executable):
        if not path.is_file():
            raise ValueError(f"缺少发布入口或 SDK：{path}")
    with tempfile.TemporaryDirectory(prefix="dsh-sync-") as directory, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        server.requests, server.errors = [], []
        temporary = Path(directory)
        home, upstream, local = (temporary / name for name in ("home", "upstream", "local"))
        for path in (home, upstream, local):
            path.mkdir()
        # 不传真实凭据、代理或用户配置；上游只取回环假模型。
        environment = {"PATH": os.defpath + ":/usr/local/bin", "HOME": str(home), "TMPDIR": str(temporary),
                       "DSH_TELEMETRY_DISABLED": "1"}
        endpoint = f"http://127.0.0.1:{server.server_port}"
        serving = Thread(target=server.serve_forever, daemon=True)
        serving.start()
        try:
            remote_raw = run_entry([node, observer, build, upstream, endpoint, MODEL, PROMPT], upstream, environment)
            local_env = environment | {key: os.environ[key] for key in ("PYTHONPATH",) if key in os.environ}
            local_env |= {"DSH_BASE_URL": endpoint, "MODEL": MODEL}
            local_raw = run_entry([executable, "run", "--workspace", local, "--format", "jsonl", "--", PROMPT],
                                  local, local_env)
        finally:
            server.shutdown()
            serving.join()
        if server.errors or server.requests != ["/v1/messages", "/v1/responses"]:
            raise ValueError(f"回环请求不符合约定：{server.requests}，{server.errors}")
    digest = hashlib.sha256(json_bytes([BEHAVIOR, MODEL, PROMPT, REPLY])).hexdigest()
    try:
        sides = {"upstream": upstream_events(json.loads(remote_raw)),
                 "local": local_events([json.loads(line) for line in local_raw.splitlines()])}
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("发布入口轨迹字段不符合约定") from error
    return {name: {"version": 1, "input_sha256": digest, "events": events} for name, events in sides.items()}
