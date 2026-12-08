"""e2e 子代理场景：真实场景端到端验证，成本高，不进常规门禁，必要时手动调用。

激活独立wheel验收环境后运行：python -m pytest tests/e2e/test_subagents_e2e.py --import-mode=importlib -v
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from dsh_lua import ApplicationSpec, RunInput, open_application

# 复用 tests/integration/test_subagents.py 的已验证夹具
_HELPERS_SPEC = spec_from_file_location(
    "e2e_subagent_helpers",
    Path(__file__).resolve().parent.parent / "integration" / "test_subagents.py")
helpers = module_from_spec(_HELPERS_SPEC)
_HELPERS_SPEC.loader.exec_module(helpers)

bounded = helpers.bounded
tool_calls = helpers.tool_calls
tool_results = helpers.tool_results
notifications = helpers.notifications
receipt = helpers.receipt
relation = helpers.relation
tree_wait = helpers.tree_wait
Script = helpers.Script
subagent_with_model = helpers.subagent_with_model
MODEL_SELECTION_OVERLAY = helpers.MODEL_SELECTION_OVERLAY


@bounded
async def test_ac_sa_043_e2e():
    """e2e：父模型自决指定 gpt-5.6-luna 派子代理实现小网页，观察透传与产出。

    model_selection 开启后，父模型自决为子委派指定 provider/model；
    子代理被启动并产出小网页 HTML；观察：
    - 透传字段到达子模型请求（provider/model 与父指定一致）
    - 子代理产出的小网页正文进入子 session 消息
    """
    WEBPAGE = "<!doctype html><html><body><h1>小网页</h1></body></html>"

    async def child(request, count):
        return WEBPAGE

    script = Script(names=("webpage",), child_reply=child)

    async def root(request, count):
        if count == 1:
            return tool_calls(subagent_with_model("webpage", "webpage",
                provider="openai", model="gpt-5.6-luna"))
        receipt(tool_results(request)[-1], "webpage")
        if notifications(request):
            return "已收到小网页完成通知"
        return "父首轮结束"

    script.root_reply = root
    spec = ApplicationSpec(model_transport=script, caller_overlay=MODEL_SELECTION_OVERLAY)
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("派 gpt-5.6-luna 实现小网页"))
        result = await tree_wait(app, handle)
        assert result["state"] == "succeeded"
        assert result["text"] == "已收到小网页完成通知"

        # 观察一：透传字段到达子模型请求
        child_request = script.children["webpage"][0]
        assert child_request.get("provider") == "openai"
        assert child_request.get("model") == "gpt-5.6-luna"
        assert "reasoning_effort" not in child_request

        # 观察二：子代理产出小网页正文入子 session 消息
        linked = await relation(app, handle, "webpage")
        history = await app.invoke("agent_history", {"session_id": linked["child_session_id"]})
        assistant_texts = [m["text"] for m in history["messages"]
                           if m.get("role") == "assistant" and m.get("text")]
        assert WEBPAGE in assistant_texts, f"子代理应产出小网页，实际 {assistant_texts}"
