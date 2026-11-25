# 验收契约：命令行

> 功能来源：[命令行](../../docs/features/cli.md)；设计：[D-CL-001](../../docs/designs/D-CL-001-standalone-streaming-cli.md)
> 先运行 `feat-verify check`；通过后，在项目根目录执行 `python -m pytest` 加表中 `文件::测试名`。全部用例启动已安装的 `dsh-lua` 发布命令；模型请求只发往回环夹具，不需要真实凭据。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-CL-001 | F-CL-001 | 不装 TUI 的环境能用发布命令创建会话并结算一轮 | 进程：安装基础包，启动命令，将 JSONL 结果与假模型响应对照 | `tests/integration/test_cli.py` | `test_ac_cl_001` |
| AC-CL-002 | F-CL-001 | 新进程指定原会话 ID 后，模型请求包含上一轮已提交正文 | 进程：两次启动使用相同工作区和数据目录，捕获第二次模型请求 | `tests/integration/test_cli.py` | `test_ac_cl_002` |
| AC-CL-003 | F-CL-002 | 假模型未释放终态屏障前，调用方已从真实管道读到 JSONL 预览 | 进程：假模型只发第一段，测试读到 `preview` 才放行结束 | `tests/integration/test_cli.py` | `test_ac_cl_003` |
| AC-CL-004 | F-CL-002 | 假模型未结束时，文本模式已输出首段 | 进程：管道读取 UTF-8 文本，读到首段才放行结束 | `tests/integration/test_cli.py` | `test_ac_cl_004` |
| AC-CL-005 | F-CL-003 | 运行时产生诊断时，stdout 每行仍能解析为版本化机器帧 | 进程：启用常规日志，分别读取 stdout 与 stderr 并校验帧 schema | `tests/integration/test_cli.py` | `test_ac_cl_005` |
| AC-CL-006 | F-CL-003 | 模型失败时 stdout 只有一个 `result`，且它是最后一帧 | 进程：令假模型在已接受请求后报错，读至 EOF 检查帧序列 | `tests/integration/test_cli.py` | `test_ac_cl_006` |
| AC-CL-007 | F-CL-003 | 持久事实全部输出后，成功命令以 `0` 退出 | 进程：用该轮历史核对已输出的公开事实，再检查退出码 | `tests/integration/test_cli.py` | `test_ac_cl_007` |
| AC-CL-008 | F-CL-004 | 取消后根轮次终态出现在所属子轮次终态之后 | 进程：挂起子模型，向 CLI 发送 `SIGINT`，在输出中按项目事件序号比对 | `tests/integration/test_cli.py` | `test_ac_cl_008` |
| AC-CL-009 | F-CL-004 | `SIGINT` 获得取消结算时退出码为 `130` | 进程：假模型在屏障等待，确认轮次接纳后发送信号，收集结果与退出码 | `tests/integration/test_cli.py` | `test_ac_cl_009` |
| AC-CL-010 | F-CL-005 | stdin 保持打开且不发送数据时，需审批的工具仍以拒绝结算 | 进程：通过普通配置启用要求审批的只读工具，保持 stdin 不关闭，用限时读取看到拒绝 | `tests/integration/test_cli.py` | `test_ac_cl_010` |
| AC-CL-011 | F-CL-006 | 同批 Lua 调用与委派结果可按原调用 ID 关联，子工具结果带子会话来源 | 进程：用真实 Lua worker；由回环模型发出根工具与委派，再令子代理调用 Lua 工具，对照 JSONL 中的来源与调用键 | `tests/integration/test_cli.py` | `test_ac_cl_011` |
| AC-CL-012 | F-CL-007 | 消费方停止读取且管道写满后，CLI 在写出期限和收尾预算内以 `1` 退出 | 进程：保留但不读取 stdout，在常规配置设置短写出期限，通过假模型产生大于管道容量的合法输出；不依赖终帧 | `tests/integration/test_cli.py` | `test_ac_cl_012` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无发布命令及测试锚点 |
