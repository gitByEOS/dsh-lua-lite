# D-CL-001 独立流式 CLI 与进程验收

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | TUI 不适合作为自动验收入口；只打印最终文本无法验证增量、取消或父子结算 |
| 技术背景 | [应用接口](D-AP-001-embeddable-application.md)已定义输入、轮次与观察；渠道只负责调用与编码 |
| 目标边界 | 一次调用处理一个用户请求及其Agent树，允许子通知触发父自动续轮；不启动TUI、守护进程或RPC服务 |

## 关联功能

[命令行](../features/cli.md)

## 架构设计

### 用法与接口

```sh
python -m pip install 'dsh-lua[cli]'
dsh-lua run --workspace /path/to/workspace --format jsonl -- '你好'
```

当前命令支持 POSIX、单轮输出和 OpenAI Responses SSE。从环境读取 `DSH_BASE_URL`、`DSH_API_KEY`、`MODEL`、`EFFORT`；`--model`、`--effort` 可覆盖同名配置。`DSH_BASE_URL` 是网关根地址，不是完整操作路径：去掉尾斜线后，若路径已以 `/v1` 结尾则复用，否则追加 `/v1`，再追加 `/responses`。令牌只读 `DSH_API_KEY`，不在命令行传入。`MODEL` 与 `--model` 接受 `模型名[上限]`，例如 `gpt-6.1-terra[1m]`。上限为正整数 token 数，`k`、`m` 分别按 1,000、1,000,000 倍换算，大小写等价。非法或超过有符号 64 位整数范围的上限在发请求前拒绝。只有模型名发往网关；`max_context` 作为本地配置进入 Lua 模型输入，并出现在每个 JSONL `model_input` 事件中。省略后缀时不附带该字段。本切片不计数、截断或压缩上下文，也不改变输出 token 上限或承诺网关实际容量。

```sh
# 先通过环境注入 DSH_API_KEY，不在命令行传入令牌
DSH_BASE_URL=http://localhost:11434 MODEL=gpt-6.1-terra EFFORT=high \
  dsh-lua run --workspace /path/to/workspace --permission-mode workspace-write \
  -- '用工具创建离线待办清单 todo.html'
```

远程端点只允许 HTTPS；HTTP 仅允许数字回环地址或严格映射到回环的 `localhost`，不跟随重定向。令牌不进入模型参数、Lua 轮次或输出。Responses 的工具调用只在成功终态后交给 Lua；后续请求按原调用 ID 发送结果，网关续接材料不进入公开帧。传输使用 `parallel_tool_calls=false` 满足当前网关协议，不改变 Lua 对收到的批次的调度规则。

`--max-parallel-tool-calls` 覆盖 `DSH_MAX_PARALLEL_TOOL_CALLS`，两者省略时默认 10；只接受正整数，非法环境值在模型请求前输出 `invalid_max_parallel_tool_calls` 并退出 2；非法参数语法沿用 argparse，只向 stderr 输出诊断并退出 2。参数覆盖非法环境值后可正常运行。该配置同时用于 Lua 滚动调度与应用 worker 池，不改变独立的每批 64 调用预算；Responses 仍限制 64 个输出项，不再另设 8 调用上限。CLI 不提供任意工具源码或模块导入旗标。

`--max-steps` 限制本轮模型往返次数；省略或未设 `DSH_MAX_STEPS` 时不限制。达到上限时若模型仍要调工具，轮次以 `model_step_limit` 失败。`--write-timeout` 限制单次写出等待。当前 backend profile 使用项目 SQLite。`--session` 对根会话 id 跨进程恢复，子会话 id 报 `subagent_not_resumable`。`--config` 装配入口仍待交付。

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

### 持久会话与历史查询（目标接口）

历史读取和导出复用[D-AP-001](D-AP-001-embeddable-application.md)的服务，不在CLI重新解释会话。用独立的一次性命令承接只读需求，避免为查看日志启动模型或引入长期服务；当前可用入口以README为准。

```sh
# 目标接口示意：使用显式项目身份，避免从当前目录猜历史归属
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua history list --project <project_id> --format jsonl
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua history show --project <project_id> --session <session_id> --format jsonl
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua history show --project <project_id> --session <root_id> --tree --format jsonl
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua export --project <project_id> --session <root_id> --max-bytes <正整数字节数> --format jsonl
```

| 行为 | 规划契约 |
|---|---|
| home | CLI读取`DSH_LUA_HOME`后显式传给`ApplicationSpec.project_home`，未设用`~/.dsh-lua`；不读取workspace配置、不扫描其他应用存储 |
| `run --session` | 仍只接一条用户输入；已有根ID必须属于该规范workspace项目，取得写权后仅恢复该树，再以新turn执行用户输入；子ID不允许续聊；未知ID不新建替代会话 |
| 项目定位 | 持久run接纳及最终结果附带真实`project_id`，与新增字段一起按本地帧契约声明；它不是新的会话身份，原session／turn及单result边界不变 |
| `history list` | 使用history profile调用`list_sessions`，列本项目根子元数据与创建来源；不依赖workspace仍存在 |
| `history show` | 不带`--tree`读指定根或子原事实；`--tree`要求根ID并按持久event_id呈现整树来源，包含主派发原文、各子工具调用／结果及正文，不执行或修复 |
| `export` | 使用同一`export_transcript`服务，`--max-bytes`为显式正整数并计入附件；目标只能是项目内新导出目录；输出实际路径、共同水位与manifest，不能把未完成导出报成功 |
| 输出 | 历史／导出默认可读text，`--format jsonl`输出一个版本化`result`，负载取相应服务返回值；不伪造accepted、preview、turn_id或执行trace，诊断只到stderr |
| 退出 | 成功0；查询不可用、损坏、发布失败／未知1；参数、项目／会话归属拒绝2；历史查询或导出无模型请求，无需模型环境和令牌 |

历史公开输出沿用脱敏投影，不包含图片base64、鉴权或私有provider续接材料；用户显式导出可能包含会话原文与私有运行记录，保持目录私有。查看历史不需要先启动`run`，也不通过Python再次实现消息投影；不增加独立`replay`命令或长期双向服务。精确请求重建是已定数据的只读API，见持久化契约。

持久run的事实只有提交确认后才发出；模型／工具副作用前flush、终态与关闭前flush，失败不能继续执行或以stdout缓存冒充成功。普通append可缓冲／组提交，`preview`仍是可丢实时预览。关闭应用、排空全部来源持久事实后才写唯一result；管道失效仍不保证消费者收到终帧。

### 核心思路

**CLI 是进程验收入口，不是库的唯一入口。** 发布命令和集成测试使用同一个入口与默认装配；无密钥测试将模型适配器指到回环假服务，用屏障控制模型与工具夹具，不在生产命令添加测试开关或任意 Python 导入选项。

### 分层与组件

```text
参数 → CLI → 应用接口 → 调度与项目存储
             ↓
           轮次流 → 文本渲染 / JSONL 编码 → stdout
SIGINT → CLI 停止本请求活动及后代 → 树收尾确认 → 退出码
```

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 帧语义 | 每行一个 UTF-8 JSON 对象，包含 `version`、`kind` 和对应负载。接纳后的首帧为 `accepted`，中间为公开持久事实 `event` 和累积预览 `preview`；正常写完时 `result` 唯一且在最后。已选定 JSONL 模式后的输入或启动拒绝只输出 `result`，不虚构轮次 ID；无法解析命令行语法时只输出 `stderr` 诊断 | 消费方能增量解析；临时预览不是历史，内部记录和凭据不直接出现在通道 |
| 标识与顺序 | 已接纳帧绑定 `session_id`、`turn_id`；持久帧带 `event_id` 与来源会话，预览带 `stream_id` 和 `revision`；子代理事件保留来源会话；终态与预览冲突时以已提交消息为准 | 并行时可关联父子、工具与流；项目序号跳跃不代表丢事件 |
| 实时输出 | JSONL 每帧一行并刷新，文本模式每段刷新；为慢读者合并临时预览，持久帧由游标读取；输出写入必须可中止，不允许阻塞写线程无限阻挡进程退出 | CLI 隔着真实管道也能验证首帧，慢消费者不能拖住持久写入 |
| CLI 装配 | 加载与嵌入入口相同的 `backend` profile。命令行目前没有 `--config`；覆盖只存在于嵌入 `ApplicationSpec` 的调用方条目。参数只覆盖其负责的字段；模型、存储及审批均由已装配的 Lua 插件提供。Python 宿主从指定来源读取凭据，不写入项目、命令行或事件 | 假模型通过公开装配接入；CLI 不私建业务循环或替换默认 provider |
| 审批与取消 | CLI无交互时拒绝待审并记录；当前SIGINT取消单轮，TASK-010扩展为显式停止本请求活动及后代，等待树收尾。TUI与嵌入宿主可交互审批，不通过stdin引入第二套协议 | 自动化不等无人回答；渠道停止请求树不偷换普通Agent interrupt语义 |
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

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | `jsonl` 模式下，应用日志、进度条及 worker 输出不污染 stdout；持久消息和轮次终态不得伪造 |
| 不变量 | 渠道不能提升调用权限；收到用户中断后，未结算的后代按同一运行时契约收尾 |
| 约束 | CLI 流协议独立版本化；只将通过检查的公开帧写入 stdout，不暴露 Lua 对象、凭据或内部栈 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-11-24 | 首版规划 | 必须从真实 CLI 子进程读到中间帧；仅在 Python 中遍历迭代器不算通过 |
| 2026-11-27 | 按现码复核 | 固定 Responses 拼路径；`--config` 未交付；权限两档；`max_steps` 可配、默认不限制 |
| 2026-11-30 | 修订 | 历史／导出复用嵌入服务；不新增replay框架或查询专用业务内核 |
