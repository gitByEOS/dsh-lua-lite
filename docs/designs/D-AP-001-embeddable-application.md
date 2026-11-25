# D-AP-001 可嵌入后端与插件装配

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 外部项目需要直接使用并定制后端，不应依赖某个终端界面、全局进程配置或日志格式 |
| 技术背景 | [Lua Cordis](D-PL-001-lua-cordis-parity.md)拥有服务图；openJiuwen 的 [Python Runner](../../../agent-core/openjiuwen/core/runner/runner.py#L408-L472)提供进程内调用参考 |
| 目标边界 | 后端先于渠道交付；Python 提供嵌入接口，始终运行同一套 Lua 插件，不另建 Python 业务内核或 App Server |

## 关联功能

[应用接口](../features/application.md)

## 架构设计

### 用法与接口

```python
from dsh_lua import RunInput, open_application

async with open_application(spec) as app:
    run = await app.start_turn(RunInput(session_id=session_id, prompt=prompt))
    async for frame in run.frames():
        consume(frame)
    outcome = await run.result()
```

接口草图：`spec` 指定项目、profile、Lua 插件根与覆盖项。一个应用实例绑定一个项目。`session_id=None` 时随轮次创建会话；显式 ID 必须指向同项目已有的根会话。接纳提交后返回 `session_id` 和 `turn_id`；同会话已有活跃轮次时返回忙碌，不隐式排队。

`frames()` 是单消费者异步迭代器，`result()` 独立等待终态；关闭观察或取消某个等待者都不取消轮次。`cancel_turn(session_id, turn_id)` 显式取消，`respond_approval(request_id, decision)` 只答复当前实例中所属轮次仍在途的待决请求。历史与持久追读不依赖活跃轮次。

### 核心思路

**嵌入 API 是 Lua 服务图的调用入口，不是第二个运行时。** 调用方通过 profile、bundle、条目覆盖与服务作用域配置模型、工具、权限、提示词和委派。CLI、TUI 与外部应用都走这个入口；不能直接注册到活动调度器、写库或调用 worker。

### 分层与组件

```text
外部 Python 项目 ─┐
channels/cli ────┼→ Python 嵌入接口 → Lua Context → 应用服务 → 业务插件
channels/tui ────┘                                    └→ Python 平台原语
```

`api/` 定义公开类型，`application/` 封装跨语言调用及实例生命周期，`host/` 实现平台原语；轮次、工具、权限、子代理、会话视图等业务规则在 Lua 插件。`bootstrap/` 装配 profile 与桥接；两个渠道互不导入，内核不依赖渠道。后端不要求 TUI 依赖，但运行必需 Lua 5.4。

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 定制 | 替换或新增 Lua provider，通过 `inject` 接线；允许可信 Python 调用方显式提供平台适配器，例如模型传输或审批交互，仍由 Lua 插件注册成服务 | 保持一套装配、注册与卸载规则，不接受工作区或模型指定 Python 导入 |
| 配置与资源 | 显式传入工作区和配置；凭据由 Python 受限适配器读取，不注入工具 worker。工厂创建的资源由实例负责，借入资源由调用方管理；库不改全局工作目录、日志器、信号或事件循环 | 同一进程可装配多个项目实例，同项目仍受写锁约束 |
| 策略与观测 | 插件用命名事件实现策略、拦截和观察；最终能力调用仍经过授权边界。实际采纳的模型输入保留于会话记录，不把内部事件总线直接暴露给渠道 | 允许改行为，但不能跳过审计与提交 |
| 流过滤 | `TurnHandle` 绑定接纳事务游标和根轮次 ID，只读该轮及后代的公开事实；临时预览按 `stream_id` 和单调 `revision` 累积，可合并中间帧 | 晚到或慢速消费者仍可读完整事实，不混入下一轮 |
| 流结束 | 根终态提交后固定上界，先交付截至该水位的公开事实，再结束观察；已提交消息覆盖同一流预览。写入无法确认时通过 `result()` 报告失败，不伪造持久终态 | 结算不依赖观察者，CLI 可排空后再写终帧 |
| 审批 | 审批插件管理结构化待决请求，调用方可按 ID 重新查询与答复；观察关停不改变待决状态 | 审批不靠可丢的临时预览传递 |
| 宿主启停 | 插件装配、资源检查和存储恢复完成才就绪；关闭先停止接纳，再撤销能力、取消或排空在途活动；按依赖顺序释放 Fiber。强制回收仅限受管 worker，不合作的进程内代码报告关闭失败 | 不把关闭观察、取消轮次和卸载应用混成一种行为 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 把 CLI 或 TUI 当应用服务 | 第三方必须启动或解析终端程序才能复用后端 |
| Python 工厂替换核心业务实现 | 可以绕开装配、服务作用域和上游插件对照 |
| 为同进程调用引入 RPC | 公开 Python API 与 CLI 帧版本可以独立演进，不需要服务端协议 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 缺少业务 provider 就拒绝启动，嵌入、CLI、TUI 不各自补写业务逻辑 |
| 不变量 | 应用输出的持久事实来自已提交会话；断开观察不等于取消 |
| 约束 | Python API、CLI 帧、Lua 插件接口、worker IPC、存储格式独立版本化 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-11-24 | 首版规划 | 后端优先交付，但其业务控制面仍是 Lua Cordis |
