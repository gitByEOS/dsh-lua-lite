# 设计索引

这里收设计目录，以及从 [README](../../README.md) 移出的交付水位和行为边界。安装、最短示例和独立安装包仍在 README。

## 当前交付水位

构建包版本 `0.1.0`。已交付的是可嵌入后端与 POSIX CLI 的初始实现，另有本地非全屏 TUI、工作台和本机聊天网页。任务状态以[任务队列](../task.md)为准。

已有：Lua 插件装配、轮次与流式模型、工作区文件和图片工具、同批只读并行、取消、会话事实轨迹、可配置的模型步数上限。本地一级子代理可返回启动回执，并在完成后通知父代理。CLI 等待本请求的树稳定后结束。项目会话、附件、显式历史查询及可继续子代理冷恢复已交付。进程内后台任务、持久 Shell 与权限三态已在 macOS 安装包通过产品验收。活工作不跨重启。Linux bwrap 仍无实机。独立 TUI 已提供本地输入、历史、预览、工具与子代理状态、审批与取消，尚非全部研究需求。

预览切片和证据见[CLI 契约](../../tests/contracts/cli_contract.md)、[工具契约](../../tests/contracts/tools_contract.md)。首版全量门禁仍有未实现的验收锚点。

## 行为边界

### 权限、压缩与工具并发

`read-only` 拒绝路径写，`workspace-write` 允许工作区路径写，并按平台允许临时目录；调用方还可给出额外可写目录数组。`danger-full-access` 原样启动。后两档不会扩大有限文件工具的路径模型。macOS 依赖系统 Seatbelt，Linux 依赖系统 bwrap。受限执行不可用则拒绝，不降级裸 Bash。这不是根外禁读或禁网承诺。`--approval-policy never` 直接拒绝待审请求。`--permission-preset` 不能与显式权限或审批同时指定。完整状态见[权限契约](../../tests/contracts/permission_contract.md)。

`--max-steps` 或 `DSH_MAX_STEPS` 可限制本轮模型往返，省略则不限制。多图可重复指定 `--image`。模型也可调用 `read_image`。网关必须实际支持所选模型与图片输入。

配置 `模型名[上限]` 或嵌入 `ApplicationSpec.max_context` 后，网关明确报告上下文超限时，后端在同一会话压缩旧历史，保留当前输入和最近完整工具交换，再重试当前步骤一次。已交付的摘要按块请求，有次数及输出上限。[D-CP-002](D-CP-002-single-summary-continuation.md) 的一次摘要已在工作区落地，验收未通过，已交付记录仍是分块摘要。原文与图片仍留在日志和附件中。辅助模型记录标记 `purpose=compaction`。见[压缩契约](../../tests/contracts/compaction_contract.md)。

工具并发默认 10，可用 `--max-parallel-tool-calls` 或 `DSH_MAX_PARALLEL_TOOL_CALLS` 调整。参数优先，非法值在模型请求前拒绝。每批 64 调用预算独立于并发容量。可信嵌入调用方通过 `ApplicationSpec` 传入应用级源码快照，不从工作区加载代码。见[工具设计](D-TL-001-parallel-tools.md)。

### 终端

需要 POSIX 交互终端。执行模式先筛选并确认模型，确认前不装配业务。也可用 `--models-file` 选择不同连接。只读 `--project` 不要求模型或令牌。底栏显示实际模型、声明窗口、权限、真实状态与耗时。标准 Responses 用量经过公开事实校验后才显示比例。

聊天内以 `/` 发现命令：`/help`、`/tasks`、`/agents`、`/ask`、`/history`、`/resume`、`/model`、`/new`、`/stop`、`/quit`。Tab 补全。`//` 转义为普通文本。Enter 发送，Ctrl+J 换行。Esc 只隐藏弹出层。Ctrl+C 只取消当前轮。已提交正文追加到终端回滚。弹出层、输入和底栏只在固定上界 16 行的底带重画。不进入备用屏幕，不启用鼠标上报。历史只正向翻页。子会话只能看。`/model` 记下当前根的下一次模型，下一条消息才使用。

工具过程显示实际命令或文件目标。长结果有界截断。敏感值与控制序列不进入可见详情。工具确认默认拒绝。`ask_user` 由 Lua 提供单选、多选和文本答案。后台任务随普通轮次结束继续，只在底栏显示摘要。退出会收尾，重启不复活旧任务。字段与画面见[终端功能](../features/tui.md)，安装版证据见[TUI 契约](../../tests/contracts/tui_contract.md)。

### 显式装配

`run --config` 只加载显式 JSON 装配覆盖，不自动执行工作区配置或导入源码。顶层只接受 `user_overlay`、`caller_overlay`，调用方层最后生效。已知工具可选 `allow`、`deny`、`requires_approval`。CLI 不读取 stdin 答复待审操作。文件须为不超过 1 MiB 的 UTF-8 JSON 普通文件。见[同一份装配文件](D-UI-007-shared-overlay-file.md)。

### 工作台、团队与后台

工作台是本机观察入口，默认调用同一安装环境的 `dsh-lua`。页面随包安装。它保留 CLI 桥接，权限与停止沿 CLI。用法见[工作台指南](../../tests/e2e/README.md)。

Team 默认开启。没有已存模式选择的根在执行准备时初始化。多成员需要认领、依赖或统一进度时，模型使用 `team_task_*`。开启不等于自动建任务或派成员。要让无模式会话默认不提供团队工具，在显式装配里把 `agent-team` 的 `defaultEnabled` 设为 false。要连已存开启的会话一起关掉，四个入口加 `--disable-team-mode`，见 [D-TM-003](D-TM-003-disable-team-mode.md)。工作台里的「团队任务」只读公开快照。TUI `/tasks` 仍是后台 Job。

`bash` 前台交回退出码与有界输出，后台立即交回任务标识。同一所有者的前台共享持久 Shell。后台继承启动时目录和已 export 变量后独立运行。普通 turn 结束不取消后台。释放、树关闭和应用关闭会收口。活任务和环境不跨重启。一次性 CLI 不等全部后台工作。见[Jobs 契约](../../tests/contracts/jobs_contract.md)。

### 会话与子代理

[项目存储](D-PS-001-project-storage.md)是会话事件真源。[上游映射](../upstream/dsh-port-map.md)区分 DSH 服务语义和本地项目事务。恢复只读取和修复会话事实，不自动重放旧副作用，也不复活进程内 Job 或 Shell。

首版保持本地子代理、同批工具并行，以及指定轮次及其后代取消。本地子代理提供启动回执与异步完成通知。父正常轮结束不取消子。默认活跃 8、深度 1。嵌入方通过 `wait` 等待整树。可继续子使用 `send_message`。根 `start_turn` 不能把子 ID 当根。见[子代理设计](D-SA-001-local-delegation.md)、[可继续子代理](D-SA-002-continuable-subagents.md)与[子代理契约](../../tests/contracts/subagents_contract.md)。

继续子代理时，`send_message` 只取得送达确认。同一子 session 保留历史。每次自然结束后重新唤醒使用新的 activation。新应用先显式 `resume_session` 所属根，再向子发送消息。恢复本身不调用模型，也不重跑旧工具。

上游变更按[移植映射](../upstream/dsh-port-map.md)对账。`channels/cli` 与 `channels/tui` 互不调用。外部项目直接嵌入后端，不启动渠道或 App Server。

## 验收

先核对 D → F → AC 的引用，再运行锚点检查。检查须报告实际匹配的 AC 数。跳过校验不算通过。通过后才运行契约列出的 pytest 节点。

```sh
bash "$HOME/.claude/skills/feat-verify/scripts/feat_check.sh" .
```

首版产品验收仍未完成。缺少实际锚点的功能不进入产品测试。嵌入桥和 Cordis 的实现单测单独运行。

## 交付顺序

```text
Lua Cordis 语义与上游对照 → Lua 后端切片与 Python 嵌入 → 项目会话存储插件 → 独立 CLI／TUI
                                   └→ 早接 CLI 薄壳验收流、并行、委派和取消
```

## 设计目录

| 模块 | 设计 | 功能 | 验收 |
|---|---|---|---|
| Lua Cordis 与上游同步 | [D-PL-001](D-PL-001-lua-cordis-parity.md) | [插件移植](../features/plugins.md) | [插件契约](../../tests/contracts/plugins_contract.md) |
| 应用接口 | [D-AP-001](D-AP-001-embeddable-application.md) | [嵌入与定制](../features/application.md) | [应用契约](../../tests/contracts/application_contract.md) |
| 运行时 | [D-RT-001](D-RT-001-host-and-lua.md) | [运行时](../features/runtime.md) | [运行时契约](../../tests/contracts/runtime_contract.md) |
| 命令行 | [D-CL-001](D-CL-001-standalone-streaming-cli.md)、[D-CL-002](D-CL-002-time-trace.md)、[D-CL-003](D-CL-003-image-input.md)、[D-CL-004](D-CL-004-session-cache-key.md)、[D-CL-005](D-CL-005-cache-identity.md)、[D-CL-006](D-CL-006-thinking-preview.md)、[D-CL-007](D-CL-007-tls-trust.md) | [命令行](../features/cli.md) | [CLI 契约](../../tests/contracts/cli_contract.md) |
| 持久化 | [D-PS-001](D-PS-001-project-storage.md)、[D-PS-002](D-PS-002-session-title.md)、[D-PS-003](D-PS-003-projection-prefix.md) | [持久化](../features/persistence.md) | [持久化契约](../../tests/contracts/persistence_contract.md) |
| 上下文切换 | [D-CP-001](D-CP-001-same-session-context-switch.md)、[D-CP-002](D-CP-002-single-summary-continuation.md) | [上下文切换](../features/compaction.md) | [压缩契约](../../tests/contracts/compaction_contract.md) |
| 工具 | [D-TL-001](D-TL-001-parallel-tools.md)、[D-TL-002](D-TL-002-error-code.md)、[D-TL-003](D-TL-003-workspace-search.md)、[D-TL-004](D-TL-004-workspace-skills.md)、[D-TL-005](D-TL-005-user-agents-home.md)、[D-TL-006](D-TL-006-skill-catalog.md)、[D-TL-007](D-TL-007-agent-instructions.md) | [并行工具](../features/tools.md) | [工具契约](../../tests/contracts/tools_contract.md) |
| 权限 | [D-PM-001](D-PM-001-sandbox-presets.md)、[D-PM-002](D-PM-002-worktree-gitdir.md)、[D-PM-003](D-PM-003-temp-write.md)、[D-PM-004](D-PM-004-extra-writable-dirs.md) | [权限](../features/permission.md) | [权限契约](../../tests/contracts/permission_contract.md) |
| 后台与 Shell | [D-JB-001](D-JB-001-in-process-jobs.md)、[D-JB-002](D-JB-002-persistent-shell.md)、[D-JB-003](D-JB-003-jobs-and-shell-batch.md)、[D-JB-004](D-JB-004-background-shell-isolation.md) | [后台任务](../features/jobs.md) | [Jobs 契约](../../tests/contracts/jobs_contract.md) |
| 子代理 | [D-SA-001](D-SA-001-local-delegation.md)、[D-SA-002](D-SA-002-continuable-subagents.md)、[D-SA-003](D-SA-003-subagent-model-selection.md)、[D-SA-004](D-SA-004-inbox-claim.md) | [子代理](../features/subagents.md) | [子代理契约](../../tests/contracts/subagents_contract.md) |
| 团队 | [D-TM-001](D-TM-001-team-task-dag.md)、[D-TM-002](D-TM-002-stable-policy-prefix.md)、[D-TM-003](D-TM-003-disable-team-mode.md) | [团队](../features/team.md) | |
| 目标与待办 | [D-GL-001](D-GL-001-same-session-goal.md)、[D-GL-002](D-GL-002-goal-team-gate.md)、[D-TD-001](D-TD-001-session-todo.md) | [目标](../features/goal.md)、[待办](../features/todo.md) | |
| 终端 | [D-UI-001](D-UI-001-event-driven-tui.md) 至 [D-UI-009](D-UI-009-session-model-selection.md) | [终端界面](../features/tui.md) | [终端契约](../../tests/contracts/tui_contract.md) |
| 工作台 | [D-AW-001](D-AW-001-agent-workbench.md) 至 [D-AW-007](D-AW-007-project-catalog.md) | [工作台](../features/agent-workbench.md) | [工作台契约](../../tests/contracts/agent_workbench_contract.md) |
| 侧栏 | [D-SB-001](D-SB-001-embeddable-sidebar.md) | [可嵌入侧栏](../features/sidebar.md) | [侧栏契约](../../tests/contracts/sidebar_contract.md) |
| 聊天网页 | [D-CW-001](D-CW-001-local-chat-web.md)、[D-CW-002](D-CW-002-lan-listen.md)、[D-CW-003](D-CW-003-toolbar-model-usage.md) | [本机聊天网页](../features/chat-web.md) | [聊天网页契约](../../tests/contracts/chat_web_contract.md) |
| 网页样式 | [ui-styling.md](ui-styling.md) | | |

终端与工作台的中间编号都在 `docs/designs/` 下，文件名即编号。团队、目标与待办的功能说明分别跟在对应设计文内。若某格没有独立功能页或契约，该列留空。网页样式规范不占用 D 编号。
