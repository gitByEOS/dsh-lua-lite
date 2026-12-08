# D-CL-002 会话事实驱动的行为与耗时轨迹

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 独立计时摘要缺少步骤、文件操作和结果之间的关联 |
| 技术背景 | 上游 Session.append 写 `{seq,time,data}`，Agent Loop 写步骤和模型流，Tools Batch 用 `callId` 与来源序号配对；Trajectory 从这些事实投影展示 |
| 目标边界 | 复用上游事实→关联→投影的职责划分；本地内存事件与公开帧独立命名，不移植 Web/App Server 或声称完整协议兼容 |

## 关联功能

[命令行](../features/cli.md)

## 架构设计

### 用法与接口

先按[README](../../README.md#本地安装与运行)准备并激活项目环境：

```sh
dsh-lua run --workspace . --format jsonl -- '读取并修改已有网页' > run.jsonl
jq 'select(.kind == "result") | .trace.records' run.jsonl
```

### 核心思路

**Lua 会话事件是唯一行为事实，轨迹是可重建的纯投影。** Python 只提供时钟、模型流和工具执行边界的测量；不再维护独立的轮次、模型和工具历史表，不引入 `actions` 总线。关闭观察不影响事件追加或结果。旧轨迹不改写，不能从未采样的历史补造时间。

### 分层与组件

```text
时钟／模型流／worker 测量 → Lua Session 追加事实 → Lua trajectory 纯投影
                            ├→ 原始 JSONL event
                            └→ TurnHandle.result()／JSONL result.trace
```

### 上游依据

- [Session 事件信封](../../../deepseek-harness/packages/core/session/src/types.ts)：会话序号与 epoch 毫秒时间
- [Agent Loop](../../../deepseek-harness/packages/core/agent-loop/src/agent.ts)：步骤、模型消息、失败尝试及结束
- [模型流采时](../../../deepseek-harness/packages/core/agent-loop/src/assistant-stream.ts)：实时与历史复用生产端采样
- [Tools Batch](../../../deepseek-harness/packages/core/tools/src/batch.ts)：模型调用 ID 与开始事件来源关联
- [Trajectory 工具投影](../../../deepseek-harness/packages/client/ui-trajectory/src/client/trajectory-tool-definition.ts)：从事件配对而非在界面重新采时

上游工具时长包含准备、审批和按序提交等待；不是纯执行耗时。这里保留事实生命周期时间，并单列宿主执行测量，明确不同口径。

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 事件信封 | 每个公开事实有项目内 `event_id`、会话内递增 `seq`、`time`、本轮单调偏移 `elapsed_ms`、会话／轮次 ID；步骤相关事件有 `step` | 顺序不靠墙钟猜测；同会话后续轮次不重置 seq，单调时钟只用于本进程耗时 |
| 生命周期 | `step_start → model_input → model_output → tool_queued／tool_started／tool_result → step_end`；拒绝或异常仍结算已开始步骤 | 不从某次网络回调推断业务结果；没有启动的模型或工具不生成虚假执行阶段 |
| 来源关联 | 模型输入引用步骤开始 seq，输出引用输入 seq；工具排队引用模型输出 seq，工具结果引用排队 seq；步骤结束引用步骤开始 seq | 通过 `session_id + turn_id + step`、`call_id` 和来源 seq 核对，不另造请求／动作体系 |
| 行为投影 | `trace.version=2` 含 `records`、`model_steps`、`tool_calls`、终态及耗时；每项引用原事实 seq | `records` 只是已有事件的摘要视图，可从同一 JSONL 重建，不是另一份生命周期真源 |
| 工具目标 | Lua 只对已知文件工具提取已验证的根目录文件名作为 `target`；保留工具名、step、call_id、许可与结果码 | 能解释读了什么、改了什么，不复制任意参数或大块旧新正文 |
| 两种时钟 | `time` 是生产端 epoch 毫秒；`elapsed_ms` 是相对接纳的单调偏移 | 墙钟调整不让耗时倒退，不承诺跨进程高精度时钟对齐 |
| 模型测量 | `model_output.timing` 含打开偏移、首公开正文等待及流关闭耗时；生命周期由步骤和事件表示 | 首公开正文不是供应商首 token，也不是完整上游 token／思考增量计量 |
| 工具测量 | `tool_result.timing` 是取得宿主执行槽到资源回收的测量；排队和生命周期时长分别由事实推导 | 并发工具按真实结算顺序记录、模型结果仍按原调用顺序；不能把各耗时相加当总耗时 |
| 隐私 | 投影只取身份、时序、工具目标、状态、错误码和来源 seq；不包含提示词、参数正文、图片 base64、鉴权或模型续接材料 | 原始已公开输入／结果仍在 JSONL，可按 seq 显式查看；trace 不重复泄露内容 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 新增独立 `trace.actions` 并维护状态 | 与会话事实重复，容易出现状态和时序漂移 |
| 在 CLI 写出或 UI 收包时采样 | 背压、预览合并及关闭观察会扭曲计时 |
| 直接复制上游所有展示层 | 本地无 Web 渠道；应先交付事件契约与纯投影 |
| 缺失时间补当前时间或零 | 未执行阶段不应出现执行耗时；真实不足一毫秒的采样可为零 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 原 JSONL 事实与 trace 可按 seq 对照；重放投影不执行模型、工具或宿主能力 |
| 不变量 | 终帧仍唯一且最后；文本不输出轨迹；接纳前拒绝无轨迹 |
| 边界条件 | 本阶段无磁盘历史；内存事实可导出不等于持久化，不推进工具迟到结果持久日志验收 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-11-26 | 取代独立计时摘要方案 | 按上游模块职责补齐会话事实和投影，执行测量与生命周期口径分离 |
