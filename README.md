# DSH Lua

DeepSeek Harness 的 Lua 移植版：保留 Cordis 的插件装配语义，用 Lua 5.4 替代 JS／TS 插件层，Python 只负责嵌入与平台原语。项目先交付可定制后端，再交付独立渠道。当前可[嵌入执行 Lua 轮次](docs/designs/D-AP-001-embeddable-application.md#轮次接口用法)，也可安装构建包使用[单请求流式命令](docs/designs/D-CL-001-standalone-streaming-cli.md#用法与接口)。会话事实已写入项目存储，可显式恢复；进程内后台工作和Shell环境不跨重启。

## 核心诉求

[四项核心诉求与验收边界](docs/core-requirements.md)独立维护。优先级：Lua Cordis 与上游同步 → 可嵌入后端 → Cursor 式会话结构 → 独立 TUI／CLI。

## 当前交付：可嵌入后端预览版

当前构建包版本为 `0.1.0`，本次交付是可嵌入后端与 POSIX CLI 的初始实现，不是下方原规划首版的完整发布。已提供 Lua 插件装配、轮次与流式模型、工作区文件和图片工具、同批只读并行、取消、会话事实轨迹，以及可配置的模型步数上限。本地一级子代理可返回启动回执并在完成后通知父代理，CLI等待本请求的树稳定后结束。项目会话、附件、显式历史查询及可继续子代理冷恢复已交付。进程内后台任务、持久Shell与权限三态已在 macOS 安装包通过产品验收；活工作不跨重启，Linux bwrap 仍无实机；独立非全屏TUI已提供本地输入、历史、预览、工具／子代理状态、审批与取消切片，尚非全部研究需求。任务状态以[任务队列](docs/task.md)为准。

### 本地安装与运行

用[uv](https://docs.astral.sh/uv/getting-started/installation/)管理Python 3.12及以上环境和依赖；同步后激活，就可以直接使用`python`、`dsh-lua`和`dsh-lua-tui`。模型网关须提供OpenAI Responses SSE；示例`localhost:11434`仅当实际提供`/v1/responses`时可用。令牌只通过环境注入。

```sh
uv sync --extra tui
source .venv/bin/activate

export DSH_BASE_URL=http://localhost:11434
export MODEL='gpt-6.1-terra[1m]'
export EFFORT=high
# 在当前环境设置 DSH_API_KEY，若网关不需要认证则省略
mkdir -p /tmp/dsh-lua-workspace
dsh-lua run --workspace /tmp/dsh-lua-workspace --format jsonl \
  --permission-mode workspace-write -- '用工具创建一个离线待办网页 todo.html' > run.jsonl
jq 'select(.kind == "result") | .trace' run.jsonl
```

默认权限为`read-only + ask`。`read-only`拒绝路径写，`workspace-write`允许工作区路径写，`danger-full-access`原样启动；后两档不会扩大有限文件工具的路径模型。macOS依赖系统Seatbelt，Linux依赖系统bwrap，受限执行不可用则拒绝，不降级裸Bash；这不是根外禁读或禁网承诺，Linux bwrap 尚无实机证据。`--approval-policy never`直接拒绝待审请求，不是自动允许；`--permission-preset`不能与显式权限／审批同时指定，完整状态见[权限契约](tests/contracts/permission_contract.md)。`--max-steps` 或 `DSH_MAX_STEPS` 可限制本轮模型往返，省略则不限制。多图可重复指定 `--image /path/reference.jpg`；模型也可调用 `read_image`。网关必须实际支持所选模型与图片输入；`[1m]` 只声明本地上下文上限，不向网关请求扩容。

配置 `模型名[上限]` 或嵌入 `ApplicationSpec.max_context` 后，网关明确报告上下文超限时，后端会尝试在同一会话压缩旧历史，保留当前输入和最近完整工具交换，再重试当前步骤一次。摘要请求有次数及输出上限，不提前按比例压缩，不截断无法容纳的当前输入；原文与图片仍保留在日志和附件中。辅助模型记录标记 `purpose=compaction`，不会显示为普通回答；切片验收状态见[压缩契约](tests/contracts/compaction_contract.md)。

工具并发默认 10，可用 `--max-parallel-tool-calls 1` 或 `DSH_MAX_PARALLEL_TOOL_CALLS=1` 调整；参数优先，非法值在模型请求前拒绝。每批 64 调用预算独立于并发容量，同批写操作仍与前后读取隔离。可信嵌入调用方通过 `ApplicationSpec(max_parallel_tool_calls=10, tool_modules={"tools.probe": "..."})` 传入应用级源码快照，模块必须是非空 UTF-8 和逻辑 Lua 名称；不从工作区加载代码。常驻进程复用不复用调用的 Lua state 或模块缓存，能力与取消边界见[工具设计](docs/designs/D-TL-001-parallel-tools.md)。此切片验收状态以契约执行记录为准。

预览版已验证的切片和证据见[CLI 契约](tests/contracts/cli_contract.md)、[工具契约](tests/contracts/tools_contract.md)。首版全量门禁仍有未实现的验收锚点，不能以预览提交代替发布验收。

### uv工作流

首次按上面同步并激活；新终端只需`source .venv/bin/activate`。日常直接运行：

```sh
dsh-lua-workbench --workspace "$PWD"
tools/launch_tui.sh
```

`tools/launch_tui.sh` 用本仓库的 `uv run --extra tui` 启动。工作区默认是仓库根，数据目录仍是 `DSH_LUA_HOME`，未设置时为 `~/.dsh-lua`。已设置 `DSH_BASE_URL` 且没有自带 `--models-file` 时，只在 `tui-models.json` 还没有或端点变了时请求一次 `/api/tags`。选择页最后一行是 `refresh`，Enter 才再请求。额外参数会原样传给 `dsh-lua-tui`。

开发安装会读取当前源码，修改代码不用反复装包；已启动进程需重启。依赖变化再执行`uv sync --extra tui`；需要浏览器E2E依赖时加`--group e2e`，仅用CLI可把extra换成`cli`。正式验收才走[独立安装包流程](#独立安装包验收)。

### 独立终端界面

激活项目环境后运行：

```sh
# 沿用DSH_BASE_URL、MODEL、EFFORT与DSH_API_KEY环境，令牌不进入命令行
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua-tui --workspace /path/to/workspace \
  --permission-mode read-only --approval-tool read_file
# 无需模型环境，只读查看已有项目
DSH_LUA_HOME=/private/path/dsh-lua dsh-lua-tui --project <project_id> --session <session_id>
```

需要POSIX交互终端；执行模式先筛选并确认模型，确认前不装配业务；也可用`--models-file /private/path/models.json`选择不同连接，同名模型按稳定候选区分，凭据只引用环境变量。只读`--project`不要求模型或令牌。最底部statusline显示实际模型、声明窗口、权限、真实状态与耗时；标准Responses用量经过公开事实校验后才显示比例，无usage时显示不可用，不估token或费用。

聊天内以`/`发现命令：`/help`帮助、`/tasks`后台任务与独立输出、`/agents`当前树、`/ask`工具确认及问题回答、`/history`会话预览、`/resume`选择根会话续聊或`/resume <session_id>`直接选择，`/new`新根、`/stop`只停选定轮次、`/quit`直接收尾退出。Tab补全，模糊候选先补全再明确执行，未知命令不发模型；`//`转义为普通文本。Enter发送，Ctrl+J换行，终端粘贴不执行；Esc仅隐藏Pop／候选，Ctrl+C只取消当前轮。已提交正文像日志一样追加到终端主屏幕回滚，预览／Pop／输入／statusline只在固定上界16行底带重画；不进入备用屏幕、不启用鼠标上报，滚轮、拖选和右键留给终端，应用不读取屏幕选区或写剪贴板。Pop返回保留草稿和光标；PageUp／PageDown只翻底带详情，正文历史由终端滚动。历史仅正向页，子会话只能看，明确继续根并提交文本才开新turn。

工具过程显示实际命令／文件目标，结果区分标准输出、标准错误、退出码和错误原因；长结果有界截断，敏感值与控制序列不进入可见详情。工具确认默认拒绝，显式允许不扩大文件硬权限；通用`ask_user`由Lua服务提供单选、多选、文本答案，问题与授权独立，取消后旧答复失效。多选用空格勾选、Enter提交；模型子代理目前不能直接等待用户问题。后台Job随普通轮次结束继续，仅在底部statusline显示任务摘要，不触发“正在处理”；详情通过`/tasks`查看，释放／退出会收尾，重启不复活旧Job。极小终端显示尺寸提示且禁止不可见确认。

TUI直接嵌入同一Lua后端，不启动或导入CLI控制器。当前不含Markdown富渲染、全文搜索、图片选择、导出按钮、动态切模型／权限或长期服务；候选文件字段见[终端功能](docs/features/tui.md)，安装版真实PTY、轻量Pop与视觉证据见[TUI契约](tests/contracts/tui_contract.md)。

### 显式配置工具审批

`run --config /path/assembly.json` 只加载显式 JSON 装配覆盖，不自动执行工作区配置或导入源码。例如要求读取文件前确认：

```json
{
  "caller_overlay": [
    {
      "op": "replace",
      "id": "permission-policy",
      "plugin": "permission-policy",
      "config": {"tools": {"read_file": "requires_approval"}}
    }
  ]
}
```

顶层只接受 `user_overlay`、`caller_overlay`，调用方层最后生效；已知工具可选 `allow`、`deny`、`requires_approval`，未列项保留默认策略。CLI 不读取 stdin 答复待审操作：`ask` 由渠道拒绝，`never` 由策略路径直接拒绝；两者都不扩大 `--permission-mode` 的文件边界。文件须为不超过 1 MiB 的 UTF-8 JSON 普通文件，无效装配在模型请求前拒绝。新增配置与 TUI 前验收边界见[核验记录](docs/upstream/tui-readiness.md)。

### Agent工作台

`channels/agent_workbench`是本项目代理观察运行的工作入口，安装后可在任意工作区启动：

```sh
dsh-lua-workbench --workspace /path/to/workspace
```

打开打印的本机网址，提交任务、检查模型／工具／子代理／团队及缓存命中，或导入已有JSONL日志。默认调用同一安装环境的`dsh-lua`，需要其他版本时显式`--cli /path/to/dsh-lua`；页面随包安装，不依赖源码测试目录。工作台保留CLI桥接，不是第二套Agent后端或远程Web服务，权限与停止沿CLI，详细用法见[工作台指南](tests/e2e/README.md)。

### 团队任务与调试

Team默认开启，不需要额外配置；没有已存模式选择的根在执行准备时初始化，历史明确true／false不覆盖。多成员需要认领、依赖或统一任务进度时，模型可用四个`team_task_*`工具；独立调查仍可直接`subagent`。开启不等于自动建任务、派成员或唤醒下游；这些仍由模型使用`subagent`／`send_message`明确执行。

要让无模式会话默认不提供团队工具，在显式装配文件中设置：

```json
{"caller_overlay":[{"op":"replace","id":"agent-team","plugin":"agent-team","config":{"defaultEnabled":false}}]}
```

[Agent工作台](tests/e2e/README.md)的“团队任务”仅读公开快照：已完成、已认领、可认领、等待依赖及更新时间。`in_progress`只是已认领，不证明任务实际启动；没有任务失败／心跳事实，不推断超时、故障根因或重跑集合。TUI `/tasks`仍是后台Job，不混入任务板。

### 进程内后台与持久Shell

模型工具`bash({command, background?, timeout_ms?})`前台交回退出码与有界输出，后台立即交回`bash-`任务标识；`job_list`、`job_output({job_id, wait_ms?})`和`job_kill({job_id})`仅控制所属会话。同一所有者前台共享真实持久Shell；后台继承启动时目录和已export变量后独立运行，cd／export不回写前台，长服务不占前台执行槽。前台exit／执行超时／运行取消后重建干净环境，排队取消不杀正在执行的命令；后台停止／超时只回收自身进程组。

嵌入方通过`app.invoke("job_list", {"session_id": owner})`及同名控制读取，也可用`job_observe`按绝对偏移观察而不消耗模型游标；`dispose_session`释放所属会话资源。普通turn结束或单Agent中断不取消后台，释放／树关闭／应用关闭会收口。活任务和环境不跨重启；一次性CLI不等全部后台工作，完成水位到达就关闭并停止剩余命令，不是长期后台server。分项证据与未通过边界见[Jobs契约](tests/contracts/jobs_contract.md)。

### 持久化设计边界

[项目存储设计](docs/designs/D-PS-001-project-storage.md)规划会话事件真源、append／flush耐久边界、根子历史查询、附件与显式导出；[上游映射](docs/upstream/dsh-port-map.md#持久化语义对账目标与有意差异)区分DSH服务语义和本地项目事务增强。`project_home`、`history`、`export`及跨进程`--session`已有安装入口；恢复只读取与修复会话事实，不自动重放旧副作用，也不复活进程内Job或Shell。

## 原规划首版门槛

由 Lua 插件提供轮次、模型、工具、权限、会话与委派，移除必需提供方时拒绝启动。首版保持本地子代理、同批工具并行、同一 Lua 插件的独立调用可重叠，以及指定轮次及其后代取消。发布 CLI 支持流式验收；后端不依赖 CLI 或 TUI，但必须运行 Lua。上游变更按[移植映射](docs/upstream/dsh-port-map.md)对账，未移植或有意不同的行为明确记录。

本地子代理按DSH路径提供`subagent`启动回执与异步完成通知，父正常轮结束不取消子，通知可唤醒父后续轮；默认活跃8、深度1。嵌入方通过`app.invoke("wait", {"session_id": run.session_id})`等待整树，通过`observe`／`get_delegation`查询来源，旧轮`result()`仍只结算该轮。`interrupt_agent`只停当前Agent，`stop_descendants`按来源停止子，`stop_tree`排空本请求树。可继续子使用`send_message`，根`start_turn`仍不能把子ID当根。详见[子代理设计](docs/designs/D-SA-001-local-delegation.md)、[可继续子代理](docs/designs/D-SA-002-continuable-subagents.md)与[验收契约](tests/contracts/subagents_contract.md)。优菈第五轮Pass仅覆盖实例内切片，首版仍有63个失联锚点。

### 继续子代理的会话

默认本地`spawn`支持继续接收任务：模型调用`send_message({agent: "worker", message: "继续核验"})`，只取得送达确认，不阻塞等待答案。嵌入方使用`await app.invoke("send_message", {"session_id": root_id, "agent": "worker", "message": "继续核验"})`，随后通过`wait/observe/agent_history`观察。同一子session保留历史，每次自然结束后重新唤醒使用新的activation；一次性提供方仍拒绝后续输入。

新应用先显式`resume_session`所属根，再向原子发送消息；恢复本身不调用模型、不重跑旧工具。目标原创建权限、压缩表面、父子来源和未消费消息保持，不从当前父或发送者重新授予权限。具体交付状态见子代理契约，不把设计或测试锚点当作验收通过。

## 目录

```text
lua/
  cordis/           Context、Fiber、服务、事件与 Loader
  bridge/           模块环境、协程挂起与结构化值
  plugins/          轮次、模型、工具、权限、会话、存储与子代理
  bundles/          可复用的插件条目组合
  profiles/         后端装配入口，渠道复用同一组合
src/dsh_lua/
  api/              公开输入、结果和事件类型
  application/      Python 嵌入接口与 Lua 应用实例管理
  host/             异步 I/O、事务、凭据、许可执行与 worker
  bootstrap/        启动 Lua、加载指定 profile
  channels/
    cli/            独立命令入口、文本流与 JSONL 编码
    tui/            独立终端入口、控制器、视图模型与渲染
    agent_workbench/ 本机工作台、CLI桥接与公开上下文页面
docs/
  upstream/         移植映射与上游同步记录
  designs/          设计取舍（D）
  features/         可观测功能清单（F）
tests/
  contracts/        验收映射（AC）
  integration/      发布 CLI 进程、嵌入、插件语义与持久化验收
```

## 文档索引

| 模块 | 设计 | 功能 | 验收 |
|---|---|---|---|
| Lua Cordis 与上游同步 | [D-PL-001](docs/designs/D-PL-001-lua-cordis-parity.md) | [插件移植](docs/features/plugins.md) | [插件契约](tests/contracts/plugins_contract.md) |
| 应用接口 | [D-AP-001](docs/designs/D-AP-001-embeddable-application.md) | [嵌入与定制](docs/features/application.md) | [应用契约](tests/contracts/application_contract.md) |
| 命令行 | [D-CL-001](docs/designs/D-CL-001-standalone-streaming-cli.md)、[耗时轨迹 D-CL-002](docs/designs/D-CL-002-time-trace.md)、[图片输入 D-CL-003](docs/designs/D-CL-003-image-input.md) | [命令行](docs/features/cli.md) | [CLI 契约](tests/contracts/cli_contract.md) |
| 运行时 | [D-RT-001](docs/designs/D-RT-001-host-and-lua.md) | [运行时](docs/features/runtime.md) | [运行时契约](tests/contracts/runtime_contract.md) |
| 持久化 | [D-PS-001](docs/designs/D-PS-001-project-storage.md) | [持久化](docs/features/persistence.md) | [持久化契约](tests/contracts/persistence_contract.md) |
| 并行工具 | [D-TL-001](docs/designs/D-TL-001-parallel-tools.md) | [并行工具](docs/features/tools.md) | [工具契约](tests/contracts/tools_contract.md) |
| 子代理 | [D-SA-001](docs/designs/D-SA-001-local-delegation.md) | [子代理](docs/features/subagents.md) | [子代理契约](tests/contracts/subagents_contract.md) |
| 后台任务与持久Shell | [D-JB-003](docs/designs/D-JB-003-jobs-and-shell-batch.md) | [后台任务](docs/features/jobs.md) | [Jobs契约](tests/contracts/jobs_contract.md) |
| 权限三态 | [D-PM-001](docs/designs/D-PM-001-sandbox-presets.md) | [权限](docs/features/permission.md) | [权限契约](tests/contracts/permission_contract.md) |
| 上下文切换 | [D-CP-001](docs/designs/D-CP-001-same-session-context-switch.md) | [上下文切换](docs/features/compaction.md) | [压缩契约](tests/contracts/compaction_contract.md) |
| 终端界面 | [D-UI-001](docs/designs/D-UI-001-event-driven-tui.md) | [终端界面](docs/features/tui.md) | [终端界面契约](tests/contracts/tui_contract.md) |
| Agent工作台 | [D-AW-001](docs/designs/D-AW-001-agent-workbench.md) | [Agent工作台](docs/features/agent-workbench.md) | [工作台契约](tests/contracts/agent_workbench_contract.md) |

## 交付顺序

```text
Lua Cordis 语义与上游对照 → Lua 后端切片与 Python 嵌入 → 项目会话存储插件 → 独立 CLI／TUI
                                   └→ 早接 CLI 薄壳验收流、并行、委派和取消
```

后端阶段用临时存储插件验证替换性；首版发布仍须通过项目存储契约。`channels/cli` 与 `channels/tui` 互不调用。CLI 的文本流与版本化 JSONL 作为集成验收入口；TUI 只管理终端视图模型。外部项目直接嵌入后端，不启动渠道或 App Server。上游会话不在此处写入或转换。

## 验收方式

先核对 D → F → AC 的引用，再运行下方锚点检查。检查须报告实际匹配的 AC 数；跳过校验不算通过。通过后才运行契约列出的 pytest 节点。

```sh
bash "$HOME/.claude/skills/feat-verify/scripts/feat_check.sh" .
```

首版产品验收仍未完成；缺少实际锚点的功能不进入产品测试。嵌入桥和Cordis的实现单测单独运行，不以空测试或跳过测试替代证据。

### 独立安装包验收

日常开发不需要这一步；产品验收才使用独立环境安装非可编辑wheel，不用开发环境代替。

<details>
<summary>构建并准备独立验收环境</summary>

在项目根执行，重跑时选择新的临时目录：

```sh
uv build --out-dir /tmp/dsh-lua-dist
uv export --locked --all-extras --group e2e --no-emit-project \
  --output-file /tmp/dsh-lua-test-requirements.txt
uv venv /tmp/dsh-lua-verify
uv pip install --python /tmp/dsh-lua-verify/bin/python \
  '/tmp/dsh-lua-dist/dsh_lua-0.1.0-py3-none-any.whl[tui]' \
  --requirements /tmp/dsh-lua-test-requirements.txt
source /tmp/dsh-lua-verify/bin/activate

export DSH_LUA_EXECUTABLE="$VIRTUAL_ENV/bin/dsh-lua"
export DSH_LUA_TUI_EXECUTABLE="$VIRTUAL_ENV/bin/dsh-lua-tui"
# 官方受影响模块门禁通过后，再执行对应契约节点
python -m pytest tests/unit --import-mode=importlib -q
```

构建默认经sdist生成干净wheel；导出锁定依赖时排除源码项目。验收环境激活后直接使用`python`和已安装入口，不在其中执行项目同步。仅需CLI时选择`[cli]`及对应依赖。维护依赖使用`uv lock`，检查锁文件使用`uv lock --check`。

</details>

手动网页E2E见[调试说明](tests/e2e/README.md)。历史执行记录原样保留；Lua5.4、bash门禁及上游Node命令不变。
