# DSH Lua 能力与核心服务

下图按实际装配展示 Lua 插件提供的服务、直接消费者及 Python 宿主边界。实线表示提供服务，虚线表示装配、消费或调用。

```mermaid
flowchart LR
  subgraph Core["Lua Cordis 运行时（冻结，不是扩展点）"]
    context["Context<br/>服务作用域 · 依赖注入"]
    fiber["Fiber<br/>依赖就绪后激活 · 有序卸载"]
    events["事件分派<br/>emit · bail · serial · parallel · waterfall"]
    loader["Loader<br/>profile／bundle／overlay · 排空后更新"]
    loader -.-> fiber
    fiber -.-> context
    events -.-> context
  end

  subgraph Plugins["backend 组合：Lua 插件与可替换服务"]
    bundle["backend profile 与 bundle"]
    session["session 插件"] --> sessionSvc["ctx.session<br/>内存会话 · 历史 · 同会话忙碌检查"]
    model["llm 插件"] --> modelSvc["ctx.llm<br/>流式调用 · 无瀑布改写"]
    compaction["compaction 插件"] --> compactionSvc["ctx.compaction<br/>确认超限 · 有界摘要 · 同步替换"]
    compaction -.-> sessionSvc
    compaction -.-> modelSvc
    tools["tools 插件"] --> toolsSvc["ctx.tools<br/>按域注册与发现"]
    workspaceTools["workspace-tools 插件<br/>文本与图片读取 · 新建与编辑"] -.-> toolsSvc
    jobs["jobs 插件"] --> jobsSvc["ctx.jobs<br/>登记 · 所有者 · 输出环 · 结算"]
    jobTools["tool-jobs 插件"] -.-> toolsSvc
    jobTools -.-> jobsSvc
    bashTool["tool-bash 插件"] -.-> toolsSvc
    bashTool -.-> jobsSvc
    jobs -.-> sessionSvc
    questions["questions 插件"] --> questionSvc["ctx.questions<br/>单选 · 多选 · 文本 · 答复与失效"]
    askTool["tool-questions 插件<br/>ask_user"] -.-> toolsSvc
    askTool -.-> questionSvc
    questions -.-> sessionSvc
    loop -.-> questionSvc
    app -.-> questionSvc
    policy["permission-policy 插件"] --> policySvc["ctx.permission_policy<br/>模型与工具许可 · 拒绝 · 要求审批"]
    loop["agent-loop 插件"] --> loopSvc["ctx.agent_loop<br/>轮次 · 审批查询与答复 · 取消"]
    loop -.-> sessionSvc
    loop -.-> modelSvc
    loop -.-> compactionSvc
    loop -.-> policySvc
    loop -.-> toolsSvc
    agent["agent 插件"] --> agentSvc["ctx.agent<br/>Agent树 · 收件箱 · 后续turn"]
    subagent["subagent 插件"] --> subagentSvc["ctx.subagent<br/>activation · 活跃8 · 深度1 · 完成通知"]
    spawn["subagent-spawn-in-process"] -.-> subagentSvc
    delegate["tool-subagent<br/>启动回执，不等子答案"] -.-> toolsSvc
    delegate -.-> subagentSvc
    message["tool-subagent-control<br/>send_message送达确认"] -.-> toolsSvc
    message -.-> subagentSvc
    subagent -.-> agentSvc
    loop -.-> agentSvc
    loop -.-> subagentSvc
    app["application 插件"] --> appSvc["ctx.application<br/>轮次 · 树wait/observe · 来源停止"]
    app -.-> loopSvc
    app -.-> agentSvc
    app -.-> subagentSvc
  end

  subgraph Entry["调用入口与宿主"]
    workbench["dsh-lua-workbench<br/>本机工作入口 · 运行／上下文／日志"]
    chatweb["dsh-lua-web<br/>本机聊天页 · 会话名单 · 侧栏"]
    cli["dsh-lua run（POSIX）<br/>文本／JSONL · SIGINT · 写出超时"]
    tui["dsh-lua-tui（POSIX）<br/>主屏幕追加打印 · 非全屏底带 · 树观察 · 审批"]
    python["Python 嵌入<br/>提交轮次 · 观察流 · 独立等待终态"]
    bridge["Lua 5.4 协程桥<br/>结构化数据 · 异步宿主调用"]
    transport["模型传输<br/>文本与工具调用 · HTTP SSE"]
    worker["独立 Lua worker<br/>同批只读并行 · 工作区文件原语"]
    shell["Shell宿主原语<br/>持久Bash · 系统文件效果沙箱"]
    workbench -.-> cli
    cli -.-> python
    tui -.-> python
    chatweb -.-> python
    python -.-> bridge
    bridge -.-> transport
    bridge -.-> worker
    bridge -.-> shell
  end

  loader -.-> bundle
  bundle -.-> session
  bundle -.-> agent
  bundle -.-> subagent
  bundle -.-> spawn
  bundle -.-> delegate
  bundle -.-> message
  bundle -.-> model
  bundle -.-> compaction
  bundle -.-> tools
  bundle -.-> workspaceTools
  bundle -.-> jobs
  bundle -.-> questions
  bundle -.-> askTool
  bundle -.-> jobTools
  bundle -.-> bashTool
  bundle -.-> policy
  bundle -.-> loop
  bundle -.-> app
  bridge -.-> appSvc
  model -.-> bridge
```

| 已支持 | 当前边界 |
|---|---|
| Cordis 装配与有序更新 | 更新由 Lua Loader 显式驱动，不等于自动热重载 |
| Lua 轮次、项目 SQLite 会话、模型流与人工审批 | 嵌入方可答复审批。CLI 默认拒绝待审并作废提问；只有显式 `--reply-fd` 才从该管道读一行结算。`--session` 恢复根会话；子会话 id 不能 `start_turn` |
| 安装版 POSIX CLI | 已通过真实管道首帧、中断与写出超时的切片验收，未通过首版全量验收 |
| [Agent工作台](features/agent-workbench.md) | `channels/agent_workbench`提供本机工作入口，标准库HTTP桥接已安装CLI，并用 `--reply-fd` 代答审批与提问。名单列出当前 home 里多个项目的根会话；顶栏只复述未结束的子会话、工具和待审。公开日志写满32MiB一段后封存并续写下一段，运行继续。启动可重复传入 `--extra-writable-dir`，也可加 `--disable-team-mode` 和 `--tls-trust`，这些都转给每次 CLI。不直接嵌入后端，不新增业务循环或远程App Server |
| [可嵌入侧栏](features/sidebar.md) | `channels/sidebar`只投影公开事件和导出静态资源；历史投影留下已结算提问和审批。浏览器接收完整快照与动作，不持有应用、HTTP或宿主截图实现。`examples/sidebar`自行装配Application和轮询，不打进安装包；跨项目静态接入见侧栏契约 |
| [本机聊天网页](features/chat-web.md) | `channels/web`提供 `dsh-lua-web`。进程内打开 Application，页面挂载侧栏。名单只列当前工作区根会话。默认只读、只听本机；`--listen` 可改绑定地址。`--permission-mode` 可选只读、工作区可写和离开隔离。省略档位时按 `high` 启动。`workspace-write` 可用 `--extra-writable-dir` 重复点名额外可写目录。`--disable-team-mode` 关闭团队模式，已存开启的会话也关掉。`DSH_TLS_TRUST` 或 `--tls-trust` 在默认信任库上追加额外 CA。工具条显示当前模型、档位和上下文环；未声明窗口时读取网关公布的 `context_length`。有 Git 头时显示更改行数。点击提交后由当前会话提交，宿主不直接写 Git。不调用 CLI、TUI 或工作台，不提供远程 App Server |
| [行为与耗时轨迹](designs/D-CL-002-time-trace.md) | 从会话事实投影步骤、文件目标、许可、结果和耗时，按 seq／调用 ID 核对；不含供应商首 token、历史存储或界面 |
| [图片输入与读图工具](designs/D-CL-003-image-input.md) | 重复 `--image` 提交多图，模型可 `read_image`；共用校验与视觉编码。用户附图与读图写入同一对象库，公开轨迹只有摘要 |
| Lua 工具注册与执行 | 按服务域发现工具，模型按原调用顺序收到结果；默认 10 槽滚动并发、独立 64 调用预算与常驻 worker 已通过安装包切片验收 |
| 工作区文件工具 | 保留原有限路径模型；`glob` 与 `grep` 只在该边界内查找。`glob` 不含 `/` 的模式匹配任意深度文件名，`**` 跨越目录。`path` 省略、空串、`.` 或 `./` 时从工作区根查找。查找调用的公开 `display` 在有具体路径和不同的 `pattern` 时写成 `路径 中 pattern`，否则写路径或 `pattern`。`read_skill` 先读工作区 `.dsh/skills` 与 `.agents/skills`，没有同名才读 `~/.agents/skills` 的 `SKILL.md`。规则按同样三处读取 `.dsh/rules`、`.agents/rules`、`~/.agents/rules`，同名只留先找到的一份，进入开发者说明。技能目录名和最后一级文件可以跟随，工作区目标留在工作区内，主目录目标留在家目录且避开当前工作区。`~/.agents`、`skills` 和规则目录不跟随，不扫描 `~/.claude/skills`。每次模型请求把规则、团队说明、技能目录、工作区指令和工具用法分成独立的 `<system-reminder>`。工具用法写明读文本用 `read_file`、列文件用 `glob`、搜正文用 `grep`，并写明不要用 bash 做同类操作。规则文件开头成对的 YAML 头不进入说明。目录只含名字和描述，正文仍由 `read_skill` 读取。工作区指令读取用户全局 `AGENTS.md`，以及项目根到工作区的 `AGENTS.md`／`CLAUDE.md` 与对应 `.local.md`。Bash由独立生产方和宿主原语执行，不由文件工具扩权。前台缺省等待120秒，上限600秒，到期转入后台；登记失败则取消该命令。可写档另允许平台临时目录，以及调用方点名的额外可写目录。三态见[权限清单](features/permission.md)，macOS安装包已验收，Linux bwrap仍无实机 |
| 可配置模型步数 | `--max-steps`／`DSH_MAX_STEPS`／`ApplicationSpec.max_steps`；省略不限制 |
| [同会话上下文切换](designs/D-CP-001-same-session-context-switch.md) | backend 新装配 `compaction`，agent_loop 在明确超限后调用；保留当前意图及最近完整工具交换，最多 64 次辅助请求与同一步一次恢复；session 原子替换并可冷重放。优菈独立验收Pass，53个压缩场景及完整安装包322项通过；不包含阈值预压 |
| 本地一级子代理 | 启动回执、子清理后通知、父后续turn、活跃8／深度1、树wait／来源停止；新增默认spawn prepare_continuable、同session消息续聊与新activation、持久descriptor/catalog及冷恢复，TASK-015 已通过。根 `start_turn` 对子仍拒绝，一次性 provider 不可续聊 |
| 本地上游对账 | 单轮文本与本地spawn异步路径已做双端实际发布入口切片对照；不代表完整行为等价 |

## 子代理投递与控制工具顺序

子初始任务追加结果／证据投递说明，原创建prompt不改；完成通知区分终态与可继续模式，最后向直接父发信时省略结束语并解释原因，认领新输入或后续工具进入调度恢复结束语。统一tools声明支持`is_concurrency_safe=false`，`send_message`形成排他屏障，其他独立读取／计算并发不变；agent-loop在逐输入认领及逐调用策略判断前通知subagent复位。`agent.latest`、`wait`及CLI最后根轮结果语义不变，不新增答案选择机制，见[D-SA-001](designs/D-SA-001-local-delegation.md)。

## 工具池契约与验收边界

`ApplicationSpec.max_parallel_tool_calls`、CLI `--max-parallel-tool-calls` 与 `DSH_MAX_PARALLEL_TOOL_CALLS` 共用配置，默认 10、仅正整数，参数优先于环境；Lua 滚动调度和 Python worker 池容量一致，同批写调用阻隔前后读取。`turn.tool_limits` 同时返回独立每批预算 64，不再另限 8 调用。

可信嵌入方通过 `ApplicationSpec.tool_modules` 显式提供 `tools.*` 逻辑模块的非空 UTF-8 源码，与包内工具合并后按应用快照；不加载工作区代码，不改变注册描述符，不引入热换代。自定义计算工具须注册及策略显式许可，宿主仍拒绝其文件能力。常驻 PID 每调用使用独立 Lua state 与 require 缓存；能力许可和 worker 槽独立，取消只回收所属调用，应用异步幂等关闭才回收全池及目录 FD。

新增 [AC-TL-014–025](../tests/contracts/tools_contract.md) 与 [AC-CL-024–026](../tests/contracts/cli_contract.md) 在TASK-009时已对旧安装复现红测并通过安装验收；当时完整回归117项及41子测试、55个AC匹配，全量缺61。当前TASK-010计数见下，历史切片不替代持久唯一终态。

TASK-010优菈第5轮Pass：完整安装包独立回归171项、41子测试，22个本任务AC匹配；全库77/140匹配、63失联、0幽灵，不放行首版。模型与能力许可可独立配置，取消覆盖pending创建且不误等同轮普通工具。

backend 同时装配待办、同会话目标与团队任务板。`todo` 以 `allowParallelInProgress=true` 加载，`tool-todo` 注册 `todo_write`。`goal`、`tool-goal` 与 `goal-round-driver` 提供 `create_goal`、`get_goal`、`update_goal`，轮次结束且条件齐备时向原会话续跑。`agent-team`默认开启；无已存`team/mode`的根（包括执行续聊的旧根）按`defaultEnabled`初始化一次，显式false可关闭，历史true／false不覆盖；`--disable-team-mode` 带上后已存 true 也关掉。只读历史查询不初始化。准备步骤才挂上 `team_task_create`、`team_task_get`、`team_task_list`、`team_task_update` 和固定 `team:policy`。这些工具在权限表里都是 compute。

后台任务、持久Shell与权限三态已接入当前装配。`workspace-write` 对链接工作区额外授权仓库 `.git`，不跟随符号链接。调用方给出的额外可写目录只在这一档生效。`session-projection` 按键折叠，一个键失败停在自己的已接受前缀。JB/PM模块门禁与 macOS 安装包验收已通过；全仓历史失联仍不放行首版，Linux bwrap仍无实机。实际边界见[后台任务](features/jobs.md)、[权限](features/permission.md)与对应契约。

CLI `run --config` 与 TUI 执行模式 `--config` 共用宿主 `read_configuration`，只接受显式 JSON 的 `user_overlay`／`caller_overlay`，仍由现有 Lua Loader 校验及装配。TUI 的 `--project` 不加载该文件。`permission-policy.config.tools` 可声明已知工具的许可／拒绝／待审策略，不改变宿主文件硬上限。JSONL 后续根／子接纳使用顶层 `turn_accepted`，不再包装为普通 `event`。本轮实现单测与产品验收分开记录，见 [TUI 前核验](upstream/tui-readiness.md)。

独立TUI直接接入同一Application：入场与聊天使用prompt_toolkit非全屏底带，正文按公开事实追加到终端主屏幕回滚，不用备用屏幕或鼠标上报；终端拥有滚轮／拖选／右键，Ctrl+C只取消所选轮次。斜杠注册命令与输入上方Pop提供历史、任务独立输出／停止、Agents、工具审批及Lua问题回答；控制器观察整树，取消只绑定所选轮次，退出统一收尾。底部statusline使用有效模型配置、权限和真实公开状态；标准Responses计量经host校验、Lua model_output.usage公开后展示输入占用，缺值不造零。`[tui]`为可选依赖，CLI与TUI互不导入。执行模式 `--config` 只调用宿主读取器，`--approval-tool` 的替换接在文件 `caller_overlay` 之后；`--project` 同时带 `--config` 时在打开界面前拒绝。通用ask_user为root-only，应用内请求令牌与工具授权分离。实际证据见[UI契约](../tests/contracts/tui_contract.md)，不代表全部研究P1或首版全量放行。

尚未接入：远程／多级子代理及TUI动态重配、全文检索、富Markdown、图片选择／导出操作与费用计量。llm尚未分发瀑布，不能在发送前改写请求。任务状态只以[任务队列](task.md)为准。
