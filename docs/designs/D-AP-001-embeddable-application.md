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

### 当前嵌入接口

安装 `dsh-lua` 后，可信 Python 调用方用 `ApplicationSpec(model_transport=...)` 装配包内 `backend`，也可显式指定 `catalog_source`、`profile`、`host_operations` 和两层覆盖。自定义 Lua 目录返回 `plugins`、`bundles`、`profiles`，可通过 `require("profiles.backend")` 复用默认目录，再用覆盖替换提供方。自定义非轮次应用仍通过 `application` 服务接收 `await app.invoke(operation, payload)`，返回单个结构化值；Python 不提供业务默认值。backend 的会话写入项目 SQLite，跨进程恢复经 `restore` 加载所属树。

同一事件循环上可并发调用，一个应用不共享另一应用的 VM 或宿主操作。`aclose()` 一开始就停止接纳，排空已接纳调用后按依赖顺序卸载 Fiber，重复调用观察同一个关闭结果。取消打开、关闭或调用等待时，先等已启动的驱动结算再交还取消；取消打开还会卸载已装配插件。调用失败与卸载失败同时发生时保留两项异常。适配器不能重入自己的应用实例；适配器不返回时不会强停进程内 Lua 或宣称关闭成功。

### 工具容量与可信源码快照

`ApplicationSpec.max_parallel_tool_calls: int = 10` 统一 Lua 调度与宿主池容量，只接受 `type=int` 且 `1 <= value < 2**63`；布尔、浮点、零负数及越界整数以 `invalid_max_parallel_tool_calls` 在任何资源创建前拒绝。该容量不等于每批 64 调用预算。

`ApplicationSpec.tool_modules: Mapping[str, str]` 默认为空映射；调用方提供逻辑名称到非空 UTF-8 源码的映射，在应用打开时与包内 `tools.*` 合并并复制，允许显式替换执行模块。名称必须匹配 `tools.<Lua标识符>[.<标识符>...]`，不接受文件路径、任意根命名空间或非字符串源码；非法输入报 `invalid_tool_modules`。这是可信代码装配而非模型输入，不读取工作区源码、不热换已打开应用的代际。注册非文件工具仍须 Lua 策略显式许可，宿主不向其开放文件能力。

同进程各应用的源码快照、worker 池和 Lua state 独立。关闭应用在排空轮次后 `await ToolProcesses.aclose()`，幂等回收常驻进程与根目录 FD；取消一轮只终止其在途调用，不关闭整个池。验收映射见 [F-TL-010–014](../features/tools.md) 与 [AC-TL-014–025](../../tests/contracts/tools_contract.md)。

### 轮次切片与发布边界

包内 `backend` profile 使用项目 SQLite 会话。Lua 在请求模型传输前完成接纳、许可和审批，终态固定公开流的结束边界。调用方可用 `get_approval(request_id)` 查询，用 `respond_approval(request_id, "allow" | "deny")` 响应；重复、越实例或过期答复不生效。默认 Lua 策略许可模型传输及访问类别匹配的已知工具，实际文件效果仍受宿主硬权限限制。可通过替换 Lua provider，或配置默认 `permission-policy.config.tools` 返回 `requires_approval` 触发人工审批。Python 仅提供异步模型传输、等待、中断、标识生成与帧递送原语，不裁定权限或轮次结果。项目存储、工具与委派已接在该 profile。

### 轮次接口用法

```python
from dsh_lua import RunInput, open_application

async with open_application(spec) as app:
    run = await app.start_turn(RunInput(session_id=session_id, prompt=prompt))
    async for frame in run.frames():
        consume(frame)
    outcome = await run.result()
```

接口草图：`spec` 指定项目、profile、Lua 插件根与覆盖项。一个应用实例绑定一个项目。`session_id=None` 时随轮次创建会话；显式 ID 必须指向同项目已有的根会话。Python 为每轮预生成 `{session_id, turn_id}`；Lua 接纳新会话时采用该 `session_id`，已有会话只用输入 ID，丢掉预生成的会话号，仍使用预生成的 `turn_id`。接纳提交后返回 `session_id` 和 `turn_id`；同会话已有活跃轮次时返回忙碌，不隐式排队。`ApplicationSpec.max_steps` 为正整数时限制该实例每轮模型步骤；省略则不限制。

`frames()` 是单消费者异步迭代器，`result()` 独立等待终态；关闭观察或取消某个等待者都不取消轮次。`cancel_turn(session_id, turn_id)` 显式取消，`respond_approval(request_id, decision)` 只答复当前实例中所属轮次仍在途的待决请求。历史与持久追读不依赖活跃轮次。

### Agent树与异步子通知（TASK-010实例内切片）

`start_turn()`／`TurnHandle`仍只驱动一轮；Agent收件箱、子activation与树级等待由已装配的Lua服务提供。子通知可生成父新轮，正式application操作通过`app.invoke`调用，业务沿[子代理设计](D-SA-001-local-delegation.md)，不以Python补写代理循环。

| 边界 | 规划语义 |
|---|---|
| 轮次句柄 | `frames()`与`result()`仍只归属该turn，旧终态不重开、不追加后续turn事实 |
| Agent／会话 | 可有多个连续turn，子完成通知是有来源的输入，可在父idle后开启新turn |
| 树等待 | 正式application操作`wait`，先等根idle，再检查pending创建、子活动、清理与待投递通知，水位稳定才返回；不是仅等待第一个TurnHandle.result |
| 树观察 | 正式application观察操作按树根及水位接收带来源事实；旧轮句柄不变成全树无界流，不依赖测试专用入口 |
| 查询与停止 | 通过`app.invoke`路由到Lua服务查询activation、interrupt Agent、停止来源后代或drain树；参数按session_id与创建来源键显式传入；未知子跟进拒绝，不覆写权限 |
| 应用关闭 | 先关闭树准入并收敛pending及子activation，之后卸载根服务；普通父turn成功不触发全树关闭 |

宿主私有启动原语复用同一runtime和驱动；公开重入保护保持。子ID绑定可信host identity并按新会话准入，不拿普通非空`RunInput.session_id`冒充创建。模型等槽纳入可取消I/O，获槽后重验状态，任何退出恰好释放许可。

通知在父下一步骤或后续turn被采纳，按会话事实重建模型输入；不能把子最终答案回填原subagent的启动回执。`max_steps`继续每轮独立，不新增必需RunBudget或grant配置。跨进程树观察与通知恢复归TASK-011。

### 可继续子代理（TASK-015）

可继续目标通过同一Lua应用操作发送消息：`await app.invoke("send_message", {"session_id": root_id, "agent": "worker", "message": "继续核验"})`，只返回`{"messageId": ...}`；随后用原`wait/observe/agent_history`等待或观察。模型工具使用同名`send_message({agent,message})`，按统一工具权限执行。完整生命周期、来源与冷恢复见[D-SA-002](D-SA-002-continuable-subagents.md)。

`start_turn(RunInput(session_id=child_id))`仍拒绝，不把子当根。新应用先显式`resume_session`所属根，再发消息唤醒原continuable子；one-shot或缺少合法descriptor/catalog的目标拒绝。子保留原权限、session及压缩表面，新的驻留期使用新run_id；恢复本身不发送模型，不重跑旧副作用。

### 持久执行与只读查询（目标接口）

执行与历史查询复用同一会话定义，按profile显式选择资源，避免查询时启动Agent；持久化取舍见[D-PS-001](D-PS-001-project-storage.md)，当前可用接口以README为准。Python不建立第二套历史业务框架。

| 入口 | 规划契约 |
|---|---|
| `ApplicationSpec.project_home`（Path或None） | 显式存储home，省略为`~/.dsh-lua`；库不自行读`DSH_LUA_HOME`，CLI解析后传入；合法路径和访问类型在宿主校验 |
| `workspace=None` | 保留现有纯模型嵌入能力；持久backend绑定该home的唯一空工作区项目，`workspace_path=null`，不以cwd补路径、不开放文件工具、不退回内存 |
| `profile="backend"` | 显式装配持久提供方与checkpoint策略；有执行请求才取得项目写权；不是查询历史的必经路径 |
| `profile="history"` | 用现有profile选择机制只装配存储读、Lua查询及导出服务，不装模型、Agent循环或工具worker；不建项目、不取写锁、不恢复 |
| `app.invoke("project_info", {})` | 执行侧读取已绑定的project_id和workspace绑定；查询profile必须显式传入project_id定位已登记项目，不凭cwd猜绑定 |
| `list_sessions` | 查询侧参数`{project_id}`，只列该项目根／子元数据及创建来源，不创建Agent |
| `read_session` | 参数`{project_id, session_id}`，返回header及已提交原事实；不持久修复未闭合尾部 |
| `read_events` | 参数`{project_id, session_id, after_seq, limit}`，after_seq为含义明确的排他游标，0表示本地首事件之前，limit为正整数 |
| `read_tree_events` | 参数`{project_id, root_session_id, after_event_id, limit}`，只含所属树已提交事实；项目游标排他、0表示开始，过滤跳号正常 |
| `export_transcript` | 查询侧参数为`{project_id, root_session_id, max_bytes}`，max_bytes为调用方显式正整数；同水位根子日志和附件发布至该项目导出目录，不接受任意输出路径 |
| `app.invoke("resume_session", {session_id})` | 执行侧显式加载根及其已登记子并修复未闭合事实，不提交用户输入、不自动唤醒模型；已有活跃根不重新修复 |
| 既有`start_turn(RunInput(session_id=...))` | ID必须为所绑定项目根会话；新进程取得写权后只恢复该根及已登记子，修复本身不执行模型；用户本次显式输入另开新turn，子仍报`subagent_not_resumable` |
| `read_model_request(project_home, project_id, event_id)` | 公开异步只读数据原语，返回指定私有请求记录的已定字段与原附件字节；不打开Lua、不派生消息、不读凭据、不启动模型／工具，不是一套历史业务服务 |

只读操作的project_id显式传入payload，不新增第二个项目绑定配置字段；调用方必须在受限home内定位，跨项目session或未知字段拒绝。逐会话与逐树分页分别使用持久seq／event_id，返回`events`及对应`next_after_seq`或`next_after_event_id`，只按已交付行推进；当前`observe`的传输cursor不能跨进程复用。历史profile不模拟运行中Agent状态，不把未闭合记录伪造为持久取消。CLI和嵌入的历史视图只调用同一Lua查询服务；零Lua请求重建是按事件键读取已定数据的例外原语，不在Python实现第二次消息投影。

持久backend在发布accepted、普通事实及终态前确认相应提交，preview除外；`result()`失败须保留提交或收尾错误，不能把磁盘失败改成内存成功。`aclose()`先阻止新准入并等待所属树取消及提交，再关闭存储句柄／写锁；历史profile关闭只释放读／导出资源。查询不受执行侧工作区写权限扩大授权，项目私有文件与对象读取仍要校验归属。

同一项目只容许一个写宿主，原来同进程多应用的并发能力在持久执行中受这一显式约束；不同project_home或项目隔离，读者可与写者并存。自定义非轮次应用不被强制创建项目。新增接口使用现有Cordis装配、作用域和生命周期，不添加通用SQL、Outbox或ReplayEngine。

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
| 定制 | 替换或新增 Lua provider，通过 `inject` 接线，只改组合条目，不改 Cordis。允许可信 Python 调用方显式提供平台适配器，例如模型传输或审批交互，仍由 Lua 插件注册成服务 | 保持一套装配、注册与卸载规则，不接受工作区或模型指定 Python／Lua 文件 |
| 配置与资源 | 显式传入工作区和配置；凭据由 Python 受限适配器读取，不注入工具 worker。工厂创建的资源由实例负责，借入资源由调用方管理；库不改全局工作目录、日志器、信号或事件循环 | 同一进程可装配多个项目实例，同项目仍受写锁约束 |
| 策略与观测 | 最终能力调用仍经过授权边界。当前 backend 把轮次事实写入会话并经 `turn.frame` 公开；Cordis 事件可供插件拦截，但 llm 尚未分发瀑布，不能当作发送前改写点。实际采纳的模型输入保留于会话记录 | 允许改行为，但不能跳过审计与提交，也不能让网关正文与日志分叉 |
| 流过滤 | `TurnHandle`绑定本turn与固定终态边界，仅收本轮事实；Agent树观察另按树根、来源和水位跟随，子通知触发的父新turn不塞入旧句柄 | 区分单轮结果与整树完成，晚读旧轮不混后续工作 |
| 流结束 | 根终态提交后固定上界，先交付截至该水位的公开事实，再结束观察；已提交消息覆盖同一流预览。写入无法确认时通过 `result()` 报告失败，不伪造持久终态 | 结算不依赖观察者，CLI 可排空后再写终帧 |
| 审批 | 审批插件管理结构化待决请求，调用方可按 ID 重新查询与答复；观察关停不改变待决状态 | 审批不靠可丢的临时预览传递 |
| 宿主启停 | 插件装配、资源检查和存储恢复完成才就绪；关闭先停止接纳，再撤销能力、取消或排空在途活动；按依赖顺序释放 Fiber。强制回收仅限受管 worker，不合作的进程内代码报告关闭失败 | 不把关闭观察、取消轮次和卸载应用混成一种行为 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 把 CLI 或 TUI 当应用服务 | 第三方必须启动或解析终端程序才能复用后端 |
| Python 工厂替换核心业务实现 | 可以绕开装配、服务作用域和上游插件对照 |
| 为同进程调用引入 RPC | 公开 Python API 与 CLI 帧版本可以独立演进，不需要服务端协议 |
| 从工作区或模型路径加载控制面 Lua | 控制面只装载可信调用方显式传入的目录，不是恶意插件沙箱 |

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
| 2026-11-27 | 按现码复核 | 身份为 `{session_id, turn_id}`；`max_steps` 可配；加插件走组合条目 |
| 2026-11-30 | 修订 | 保留无workspace，通过显式装配区分执行和只读资源；零Lua重建仅读已定事实，不另建Python业务框架 |
