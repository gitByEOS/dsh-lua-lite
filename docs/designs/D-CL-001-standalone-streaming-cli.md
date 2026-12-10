# D-CL-001 独立流式 CLI 与进程验收

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | TUI 不适合作为自动验收入口；只打印最终文本无法验证增量、取消或父子结算 |
| 技术背景 | [应用接口](D-AP-001-embeddable-application.md)已定义输入、轮次与观察；渠道只负责调用与编码 |
| 目标边界 | 一次调用处理一个用户请求及其Agent树，允许子通知触发父自动续轮；不启动TUI、守护进程或RPC服务 |

## 关联功能

[命令行](../features/cli.md)；只读查询与导出复用[持久化](../features/persistence.md)与[应用接口](../features/application.md)，渠道不另解会话

## 架构设计

### 用法与接口

```sh
uv sync --extra cli
source .venv/bin/activate
dsh-lua run --workspace /path/to/workspace --format jsonl -- '你好'
```

当前命令支持 POSIX、单轮输出和 OpenAI Responses SSE。从环境读取 `DSH_BASE_URL`、`DSH_API_KEY`、`MODEL`、`EFFORT`；`--model`、`--effort` 可覆盖同名配置。`DSH_BASE_URL` 是网关根地址，不是完整操作路径：去掉尾斜线后，若路径已以 `/v1` 结尾则复用，否则追加 `/v1`，再追加 `/responses`。令牌只读 `DSH_API_KEY`，不在命令行传入。`MODEL` 与 `--model` 接受 `模型名[上限]`，例如 `gpt-6.1-terra[1m]`。上限为正整数 token 数，`k`、`m` 分别按 1,000、1,000,000 倍换算，大小写等价。非法或超过有符号 64 位整数范围的上限在发请求前拒绝。只有模型名发往网关；`max_context` 作为本地配置进入 Lua 模型输入，并出现在每个 JSONL `model_input` 事件中。省略后缀时不附带该字段。本切片不计数、截断或压缩上下文，也不改变输出 token 上限或承诺网关实际容量。

```sh
# 先通过环境注入 DSH_API_KEY，不在命令行传入令牌
DSH_BASE_URL=http://localhost:11434 MODEL=gpt-6.1-terra EFFORT=high \
  dsh-lua run --workspace /path/to/workspace --permission-mode workspace-write \
  -- '用工具创建离线待办清单 todo.html'
```

远程端点只允许 HTTPS；HTTP 仅允许数字回环地址或严格映射到回环的 `localhost`，不跟随重定向。模型连接超时 10 秒，两次响应字节之间最多等 180 秒，避免推理静默被当成传输失败。令牌不进入模型参数、Lua 轮次或输出。Responses 的工具调用只在成功终态后交给 Lua；后续请求按原调用 ID 发送结果，网关续接材料不进入公开帧。传输使用 `parallel_tool_calls=false` 满足当前网关协议，不改变 Lua 对收到的批次的调度规则。

`--max-parallel-tool-calls` 覆盖 `DSH_MAX_PARALLEL_TOOL_CALLS`，两者省略时默认 10；只接受正整数，非法环境值在模型请求前输出 `invalid_max_parallel_tool_calls` 并退出 2；非法参数语法沿用 argparse，只向 stderr 输出诊断并退出 2。参数覆盖非法环境值后可正常运行。该配置同时用于 Lua 滚动调度与应用 worker 池，不改变独立的每批 64 调用预算；Responses 仍限制 64 个输出项，不再另设 8 调用上限。CLI 不提供任意工具源码或模块导入旗标。

`--max-steps` 限制本轮模型往返次数；省略或未设 `DSH_MAX_STEPS` 时不限制。达到上限时若模型仍要调工具，轮次以 `model_step_limit` 失败。`--write-timeout` 限制单次写出等待。当前 backend profile 使用项目 SQLite。`--session` 对根会话 id 跨进程恢复，子会话 id 报 `subagent_not_resumable`。

显式装配采用纯数据覆盖，而不是可执行配置，以复用嵌入入口的装配语义并缩小代码信任边界；拒绝隐式发现工作区配置，避免仓库内容自行决定执行环境。公开字段、限额与拒绝结果由[命令行功能清单](../features/cli.md#显式装配配置)维护。

`--permission-mode` 默认为 `read-only`，可通过 `read_file` 完整读取工作区根目录文本。显式选择 `workspace-write` 后，模型可通过 `create_file` 新建文件或用 `edit_file` 按读取摘要和唯一原文修改已有文件；摘要不符时拒绝写入。许可不按文件类型划分，也不授权通用 Shell。文件边界和冲突语义见 [D-TL-001](D-TL-001-parallel-tools.md#完整读取与前置条件编辑)。

`--format text` 只显示根轮次文本，按累积预览追加尚未输出的后缀；若没有预览则显示已提交正文。正文替换时另起一段并标明状态，不能撤回已打印文本。`--format jsonl` 逐行输出版本化结构帧。诊断只写 `stderr`。以帧和退出码判定结果，不从文本输出反推。

已接纳轮次的 JSONL 终帧附带 `trace`；计时口径、字段和查看方式见 [D-CL-002 耗时轨迹](D-CL-002-time-trace.md)。

`--image /path/reference.jpg --image /path/detail.png` 可有序提交多张本地图片；模型也可用 `read_image(file_path)` 读取工作区根图片，两者共用图片校验与视觉编码。文件限制、预算及公开摘要见 [D-CL-003 图片输入](D-CL-003-image-input.md)。

### 异步子代理的请求边界（TASK-010实例内切片）

CLI仍只接收一条用户prompt，不增加长期双工服务；同一次请求可因子完成通知产生多个父turn。`subagent`原工具结果仅是启动回执，不等子答案；调用方最终得到的`result`则等待整树稳定空闲及必要收尾，不等于首个父turn终态。

| 输出／控制 | 规划约束 |
|---|---|
| JSONL | 保留唯一根请求accepted和最终result；根／子每个turn、activation与通知均带真实来源，不能把子accepted冒充第二次根接纳 |
| 关联键 | 最终result关联初始请求，事实保留各自session_id／turn_id、root_session_id、来源父call_id及run_id；新增字段须版本化声明 |
| 文本 | 仅显示根Agent正文；每次根turn／stream切换重置累积预览基线，不把子原始正文混入或把不同根turn当同一累积字符串 |
| 完成 | 根idle、pending创建、子执行／清理及待处理通知均检查，父后续自动turn完成后再次验证水位稳定；最终text取最新根turn的助手正文，失败／取消无正文时保持空值，不拼子答案或覆盖旧轮事实；终帧trace只投影最新根turn，完整分轮轨迹从agent_history查询，不混用各轮step／call_id |
| SIGINT／写失败 | CLI显式停止本请求拥有的活动及后代，等待树收尾；不同于仅interrupt某个Agent当前轮次 |
| 持久化 | TASK-010 当时只验实例内事件与进程退出。项目 event_id、崩溃后通知和重放已由 TASK-011 交付 |

树观察与等待、子来源过滤、根turn预览重置已在安装版真实管道通过；普通轮次句柄仍不跨turn。旧AC-CL-008保留退役，027–029通过；已有TASK-009工具和流断言保持，完整发布门禁仍缺63项。

### P0 命令契约

CLI覆盖上游 Web 的会话主路径、历史、导出、审批与按调用归属，但不做 Web Host、App Server 或长期订阅。分页与投影是[D-AP-001](D-AP-001-embeddable-application.md)／[D-PS-001](D-PS-001-project-storage.md)的服务契约；一次性命令排空后写入自身帧，不把 history 做成 follow 流。

| 上游 Web 能力 | CLI 覆盖 | 有意不做 |
|---|---|---|
| prompt 提交 | `run` 新建，或 `--session` 续根会话 | 不提供 HTTP Host，不接受连续用户输入 |
| follow 流式公开事实 | `run --format jsonl` 的 `preview`／`event` | 不长期双工订阅 |
| cancel 树停止 | `SIGINT` 停止本请求树 | 不增设独立 cancel 子命令 |
| session／events 分页 + projections | `history list`／`show`；公开输出沿用脱敏投影 | 渠道不实现第二套投影；分页不暴露为 CLI 游标协议 |
| session.export ZIP + manifest | `export` 原子目录 + `manifest.json` | 不采用流式 ZIP，不允许 missing 清单 |
| waterfall + 默认拒绝 answerer | Lua 策略瀑布；渠道作默认拒绝答复者 | 不经 stdin 引入审批协议 |
| 事件日志按 callId 归属 | JSONL 保留 `call_id` 与来源会话 | 不把子助手正文混入根文本 |

#### 提交提示词与续会话

一次调用仍只接一条用户输入。无 `--session` 时新建根会话；有则只恢复该根及其已登记子，再以新 turn 执行本次输入。修复本身不发模型。支撑边界见 F-AP-011。

```text
解析参数 → 打开 backend → 取得项目写权
  ├ 无 --session → 新建根会话 → 本轮输入
  └ 有 --session → 归属校验
       ├ 子 ID → 拒绝续聊
       ├ 未知／跨项目 → 拒绝，不新建替代会话
       └ 本项目根 ID → 仅恢复该树 → 新 turn 执行本次输入
提交确认 → 唯一根 accepted（含真实 project_id）→ 观察树 → 唯一 result（同一 project_id）
```

| 行为 | 规划契约 |
|---|---|
| home | CLI 读取 `DSH_LUA_HOME` 后显式传入 `ApplicationSpec.project_home`，未设用 `~/.dsh-lua`；不读取 workspace 配置、不扫描其他应用存储 |
| 项目绑定 | 由规范 workspace 路径决定；接纳帧与终帧携带同一真实 `project_id`。它不是新的会话身份，原 `session_id`／`turn_id` 及单 result 边界不变 |
| 写权 | 持久 `run` 在副作用前取得项目独占写权；第二写者报占用并退出，不排队、不降级只读执行 |
| 续会话 | 已有根 ID 必须属于该规范 workspace 项目；取得写权后只恢复该树。子 ID 报 `subagent_not_resumable`；未知或不属于本项目的 ID 拒绝，不新建替代会话 |
| 新 turn | 恢复后的本次输入是新 turn；模型请求须包含上一轮已提交正文。不重开已结束 turn，不把恢复当一次空跑 |

#### JSONL 帧与 stdout 边界

`run` 的 JSONL 是版本化流；`history`／`export` 的 JSONL 是同协议信封下的单帧查询结果。新增字段须版本化声明，不另开一套通道。

| 字段／位置 | 规划契约 |
|---|---|
| 信封 | 每行一个 UTF-8 JSON 对象，含独立版本化的 `version` 与 `kind`；当前信封 `version=1`。不兼容变更才递增；可选字段加入须声明，不得静默改语义 |
| `kind` | 仅 `accepted`、`turn_accepted`、`preview`、`event`、`result`。消费方按 `kind` 分支，不从文本反推 |
| `accepted` | 本请求唯一根接纳，且为流中首个业务帧；携带 `session_id`、`turn_id`、真实 `project_id`。子接纳不得冒充第二次根 `accepted` |
| `turn_accepted` | 同请求内后续根／子 turn 的接纳；保留真实来源，不改变单 result 边界 |
| `preview` | 可丢累积预览，带 `stream_id` 与 `revision`；不是历史 |
| `event` | 已提交公开持久事实；负载保留 `session_id`、`turn_id`、`event_id` 及适用的 `call_id`／父来源／`run_id` |
| `result` | 唯一且位于最后。`run` 表达整树结算；已选定 JSONL 后的输入或启动拒绝只输出该帧，不虚构轮次 ID |
| stdout | 选定 `jsonl` 后每行可解析为版本化机器帧；应用日志、进度条、worker 与诊断只写 `stderr`。语法尚未解析时只有 `stderr`，不写半帧 |
| 查询帧 | `history`／`export` 的 JSONL 恰好一个 `result`，负载取相应服务返回值；不伪造 `accepted`、`preview`、`turn_id` 或执行 `trace` |

持久 `run` 的事实只有提交确认后才发出；模型／工具副作用前 flush、终态与关闭前 flush，失败不能继续执行或以 stdout 缓存冒充成功。普通 append 可缓冲／组提交，`preview` 仍是可丢实时预览。关闭应用、排空全部来源持久事实后才写唯一 `result`；管道失效仍不保证消费者收到终帧。

#### 中断与树收尾

`SIGINT` 停止的是本请求拥有的活动及后代，不是某个 Agent 的当前 turn。没有子代理时退化为原单轮取消。

```text
SIGINT → 停止本请求树（含 pending 创建与已登记后代）
  → 等待清理与取消结算 → 唯一 result（cancelled）→ 退出 130
```

| 行为 | 规划契约 |
|---|---|
| 停树 | 父已 idle、子仍运行时仍停止本请求树；不得因只 interrupt 已结束父 turn 而泄漏子 |
| 后代结算 | 未结算后代按同一运行时契约收尾，公开事实保留取消结果与来源，不改写已结束父 turn |
| 退出 | 获得取消结算后退出 `130`；取消结果写入唯一终帧。写出失败仍须收尾，不能把管道失败当取消成功 |
| 与 interrupt | 普通 Agent interrupt 只停该 Agent 当前轮次；CLI 信号不偷换该语义 |

#### 非交互审批

CLI 不是审批终端。待审请求由 Lua 策略裁决；渠道只做默认拒绝答复者。无法取得人工确认时只存在拒绝结算，不存在待答复而挂起的状态。工具策略配置复用既有插件装配，而不在渠道新增权限裁决；策略与宿主硬权限分离，防止审批选择变成文件能力授予。公开配置及拒绝行为见[命令行功能清单](../features/cli.md#显式装配配置)。

```text
requires_approval → 子或 approval_policy=never：策略层直接拒绝
                 → 否则发出待审请求 → 无 --reply-fd：CLI 立即拒绝
                                 → 有 --reply-fd：刷出请求后读一行 JSON，再按 allow／deny 结算
```

没有 `--reply-fd` 时，提问同样立即作废，不等待。该参数不是终端输入；stdin 打开且没有字节时，拒绝和作废仍然发生。细则见 [D-AW-006](D-AW-006-reply-pipe.md)。

| 行为 | 规划契约 |
|---|---|
| 默认拒绝 | 即使 stdin 保持打开且无数据，需审批的工具仍以拒绝结算，不等待终端输入 |
| `ask`／`never` | 默认 `ask` 仍走渠道拒绝，并留下待审后拒绝的公开事实；`never` 在策略层直接拒绝且不发出询问。两条路径都不读终端 |
| 收尾 | 拒绝后继续本请求树的既定收尾，不因待审挂起进程。TUI 与嵌入宿主可交互答复，不经 CLI stdin 引入第二套协议 |
| 子代理 | 子不交互审批；待审在子路径上同样拒绝，不把审批转交给父终端 |

#### 同批工具与委派结算

发布命令可在同批运行 Lua 工具与本地委派。结算按原 `call_id` 归属，不按输出顺序猜测。

| 行为 | 规划契约 |
|---|---|
| 同批 | 根批次中的 Lua 工具结果与 `subagent` 启动回执都按原 `call_id` 出现在公开事件中，并可回传到该批模型输入 |
| 启动回执 | 委派原调用只含启动回执，不包含子最终答案；完成通知另带 `run_id`／子来源，不改写旧结果 |
| 子过程 | 子工具调用与结果留在子 `session_id` 下，带真实来源；JSONL 不把子助手正文拼进根 `result.text` |
| 核对键 | 消费方用 `session_id + turn_id + call_id`（及父创建来源）关联，不另造请求／动作 ID |

#### 只读历史

查看历史不需要模型环境或令牌，也不通过先启动 `run`。命令复用同一 Lua 查询服务，不在 Python 再投影消息。支撑边界见 F-PS-001／004／010 与 F-AP-010。

```sh
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua history list --project <project_id> --format jsonl
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua history show --project <project_id> --session <session_id> --format jsonl
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua history show --project <project_id> --session <root_id> --tree --format jsonl
```

| 行为 | 规划契约 |
|---|---|
| 装配 | 使用 `history` profile：只装配存储读、查询与导出，不装模型、Agent 循环或工具 worker；不建项目、不取写锁、不恢复 |
| `history list` | 调用 `list_sessions`，列本项目根子元数据与创建来源；不依赖 workspace 仍存在 |
| `history show` | 不带 `--tree` 时读指定根或子的已提交原事实；`--tree` 要求根 ID，按持久 `event_id` 呈现整树来源，含主派发原文、各子工具调用／结果及正文 |
| 只读 | 不执行、不修复未闭合尾部、不新增历史事件。模型配置缺省或无效仍可查询；跨项目 session 或子 ID 作 `--tree` 根一律拒绝 |
| 输出／退出 | 默认可读 text；`--format jsonl` 输出一个版本化 `result`。成功 0；查询不可用或损坏 1；参数与归属拒绝 2 |

#### 显式导出

用户显式指定项目、根会话与字节上限。导出复用同一 `export_transcript` 服务；失败或结果未知不得报成功。支撑边界见 F-PS-006 与 F-AP-010。

```sh
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua export --project <project_id> --session <root_id> --max-bytes <正整数字节数> --format jsonl
```

```text
只读快照收集根子日志与附件 → 校验上限与对象完整
  ├ 超限／损坏／发布前失败 → 无可见新导出 → 失败 result → 退出 1
  ├ 原子发布确认 → 成功 result（path、共同水位、manifest）→ 退出 0
  └ 发布后无法确认 → 结果未知（可附可能路径）→ 非成功 → 退出 1
```

| 行为 | 规划契约 |
|---|---|
| `--max-bytes` | 调用方显式正整数，计入附件；省略或非法在启动前拒绝，不使用没有依据的默认上限 |
| 目标 | 只能是项目内新导出目录，不接受任意输出路径；workspace 不自动打包 |
| 成功 | 返回已发布目录的实际路径、共同水位与 manifest；清单与同水位根子日志和附件逐项一致 |
| 失败 | 总量超限、附件损坏、发布前失败均无新可见导出；发布后确认失败保留结果未知事实，可报告可能路径，但 `state` 不得为 succeeded |
| 隐私 | 导出目录默认私有，可能含会话原文与私有运行记录；凭据不入库不导出。公开 JSONL 仍脱敏，不从 stdout 反造导出文件 |

不增加独立 `replay` 命令或长期双向服务。精确请求重建是已定数据的只读 API，见持久化契约。

### 核心思路

**CLI 是进程验收入口，不是库的唯一入口。** 发布命令和集成测试使用同一个入口与默认装配；无密钥测试将模型适配器指到回环假服务，用屏障控制模型与工具夹具，不在生产命令添加测试开关或任意 Python 导入选项。

### 分层与组件

```text
run 参数 ──→ CLI ──→ backend → start_turn／观察／等待 → 文本／JSONL 流 → stdout
history／export ─→ CLI ──→ history → 查询／导出服务 → 单一 result → stdout
SIGINT ─→ 停止本请求树 → 后代取消结算 → 唯一 result → 退出 130
待审 ───→ 渠道默认拒绝 → 继续收尾（不读 stdin）
```

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 帧语义 | 每行一个 UTF-8 JSON 对象，包含 `version`、`kind` 和对应负载。接纳后的首帧为 `accepted`，中间为公开持久事实 `event` 和累积预览 `preview`；正常写完时 `result` 唯一且在最后。已选定 JSONL 模式后的输入或启动拒绝只输出 `result`，不虚构轮次 ID；无法解析命令行语法时只输出 `stderr` 诊断 | 消费方能增量解析；临时预览不是历史，内部记录和凭据不直接出现在通道 |
| 标识与顺序 | 已接纳帧绑定 `session_id`、`turn_id`；持久帧带 `event_id` 与来源会话，预览带 `stream_id` 和 `revision`；子代理事件保留来源会话；终态与预览冲突时以已提交消息为准 | 并行时可关联父子、工具与流；项目序号跳跃不代表丢事件 |
| 实时输出 | JSONL 每帧一行并刷新，文本模式每段刷新；为慢读者合并临时预览，持久帧由游标读取；输出写入必须可中止，不允许阻塞写线程无限阻挡进程退出 | CLI 隔着真实管道也能验证首帧，慢消费者不能拖住持久写入 |
| CLI 装配 | `run` 加载与嵌入入口相同的 `backend` profile；`history`／`export` 加载 `history` profile。`run --config` 显式提供纯 JSON 覆盖，对应嵌入 `ApplicationSpec.user_overlay`／`caller_overlay`；查询命令不加载该配置。参数只覆盖其负责的字段；模型、存储及审批均由已装配的 Lua 插件提供。Python 宿主从指定来源读取凭据，不写入项目、命令行或事件 | 假模型通过公开装配接入；查询不顺带启动执行；CLI 不私建业务循环或替换默认 provider |
| 续会话 | `run --session` 只恢复本项目根会话所属树，再开新 turn；未知、跨项目或子 ID 拒绝 | 消除“找不到就新建”的歧义路径；续聊与只读查询共用同一归属规则 |
| 审批与取消 | CLI 作默认拒绝答复者，不读 stdin；`SIGINT` 显式停止本请求活动及后代并等待树收尾。TUI 与嵌入宿主可交互审批，不通过 stdin 引入第二套协议 | 自动化不等无人回答；渠道停止请求树不偷换普通 Agent interrupt 语义 |
| 结算归属 | 同批 Lua 工具与委派按原 `call_id` 出现在公开 JSONL；子过程留在来源会话，完成通知不改写启动回执 | 脚本能按调用核对结果，不必从正文推断父子关系 |
| 退出语义 | 成功 `0`，轮次或输出失败 `1`，输入或启动配置拒绝 `2`，用户中断 `130`；stdout 关闭或超出写出期限时停止输出，并收尾本命令拥有的未完成轮次；不保证下游已收到终帧 | 进程状态与结果帧交叉验证；不能把管道失败当业务成功 |
| 测试职责 | CLI 子进程覆盖实际装配、跨组件成功路径、时序与退出；嵌入 API 的隔离、事务故障注入、TUI 屏幕和交互仍在各自测试中验证 | 让 CLI 验证整条路径，不把所有内部断言挤进黑盒进程测试 |

先等待本请求Agent树稳定并排空全部来源事实，再关闭应用、写唯一终帧；没有子代理时退化为原单轮边界。终帧分别表达业务结算与应用收尾结果；持久结果已提交但收尾失败时，用非零退出并保留业务结果，不能改写已提交事实。实时时序用屏障而非固定休眠：先读到预览，再通知假服务完成；没有前者就是失败。

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 使用 TUI 截屏验收内核 | 很难可靠检查事务、输出顺序和中断结果 |
| 写另一个测试专用 CLI | 无法验证安装入口、真实参数解析和实际输出约定 |
| 增设长期双工服务 | 单轮脚本和嵌入调用不需要此服务，且会引入连接、订阅与认证责任 |
| 无通用 Shell 时增加第三档权限名 | 与 `workspace-write` 无行为差异。第三档见 [D-PM-001](D-PM-001-sandbox-presets.md)，与 Shell 同批出现 |
| 经 stdin 做审批协议 | 会把非交互脚本变成隐式 TTY；审批留给 TUI／嵌入 |
| 无 `--project` 时从 cwd 猜历史 | 工作区搬迁或空绑定会把别人的历史当成当前项目 |
| 未知 `--session` 时新建替代会话 | 调用方无法区分续聊失败与新任务，归属被静默改写 |
| 导出任意用户路径或流式 ZIP | 半成品与路径逃逸无法用项目内原子发布约束；本地以目录 + manifest 为准 |
| 为 history 另建 Python 投影或 replay 命令 | 与运行时查询分叉，且会在只读路径启动业务循环 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | `jsonl` 模式下，应用日志、进度条及 worker 输出不污染 stdout；持久消息和轮次终态不得伪造 |
| 不变量 | 渠道不能提升调用权限；收到用户中断后，未结算的后代按同一运行时契约收尾 |
| 不变量 | `run --session` 未知或不属于本项目的根 ID 拒绝，不新建替代会话；子 ID 不续聊 |
| 不变量 | `history`／`export` 不装配执行 profile、不请求模型、不修复未闭合事实 |
| 不变量 | 导出仅在已发布目录确认后报告成功；失败或结果未知不得令 `result.state=succeeded` |
| 不变量 | 同批工具与委派按 `call_id` 归属；子助手正文不进入根文本 |
| 约束 | CLI 流协议独立版本化；只将通过检查的公开帧写入 stdout，不暴露 Lua 对象、凭据或内部栈 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-11-24 | 首版规划 | 必须从真实 CLI 子进程读到中间帧；仅在 Python 中遍历迭代器不算通过 |
| 2026-11-27 | 按现码复核 | 固定 Responses 拼路径；`--config` 未交付；权限两档；`max_steps` 可配、默认不限制 |
| 2026-11-30 | 修订 | 历史／导出复用嵌入服务；不新增replay框架或查询专用业务内核 |
| 2026-12-02 | 完善 P0 缺口 | 补齐续会话、JSONL 信封、停树退出 130、非交互拒绝、call_id 归属、history／export；不改已有不变量 |
| 2026-12-02 | 配置职责整改 | 依据用户直接修复授权，将本轮新增配置规格归还功能清单；保留纯数据、显式装配与权限分层的取舍，不追认上轮先实现后补契约的顺序 |
