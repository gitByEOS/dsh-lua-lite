# Todo / Goal / Team 需求溯源

## 文档定位

这是给后续开发使用的需求基线。它对照上游 DeepSeek Harness `4b399c39a6`（2026-11-22，`dsh-0.2.3-alpha.2`）说明四块能力各自解决什么、数据落在哪、谁可以改、改完谁看得见。

本文不占用 `F-*` / `AC-*`，也不进入 [task.md](../task.md)。本地尚未实现这些能力。现有 TUI `/tasks` 是本进程后台 Job，见 [终端界面](../features/tui.md)。真正开工时，按 `设计 D → 功能 F → 验收 AC` 从本文拆出可观测结果；本文保持上游语义，不把规划写成已支持链路。

本地约束沿用 [核心诉求](../core-requirements.md)：Lua 插件拥有业务，Python 只提供嵌入和平台原语。CLI 与 TUI 共用后端，互不调用。

## 四块是什么

```text
一个 Agent 会话
 ├─ todo/write          本会话清单，整表替换，无身份、无依赖
 └─ goal/change         本会话至多一个长期目标，驱动器在同一会话续跑

一棵 subagent 树的根会话
 └─ team/mode + team/task
      └─ blockedBy      任务 DAG，不是另一套系统
```

| 名称 | 解决的问题 | 不解决的问题 |
|---|---|---|
| Todo | 一个 Agent 把多步工作拆成可见清单，并跨轮、跨重新打开保留 | 多 Agent 共享、逐条修订、依赖顺序、派子代理 |
| Goal | 一个长期完成目标在多轮、恢复、fork、进程重启后仍在；满足条件时同一会话自动再开一轮 | 并行目标、按条目派子代理、任务看板 |
| Team | 一棵子代理树共享任务板：归属、修订、依赖 | 子代理的发现、发信、中断、收件箱等待 |
| DAG | Team 任务之间「必须先完成谁」的无环边，以及由此算出的 `ready` | 独立调度器、按边拉起 Agent、锁文件 |

四块都不把「子代理先结束」当成任务完成。子代理收工仍走既有完成通知；任务状态只在各自日志里变更。

## 共同规则

1. 会话日志是唯一持久权威。服务内存和界面都从日志回放，不另建一份可写数据库。
2. 每次成功修改追加完整快照或整表，拒绝后不改修订号。
3. 读给模型和界面的「当前」是读时算出来的视图。派生字段不写回日志。
4. 清单变化、目标变化、任务板变化，都不结束 `wait_agent`，不往收件箱塞一条隐式消息，也不把空闲 Agent 拉起来。要别人接着干，调用方另发 `send_message`。
5. 比较并交换使用调用方刚读到的修订。过期写入失败，不能覆盖较新事实。
6. 模型不能自报自己是根、是 Lead，或伪造会话来源。权限按活着的调用方 Agent 判定。

## R-TD Todo

### 要交付的行为

一个 Agent 会话拥有一份清单。模型用 `todo_write` 提交整份列表，新列表替换旧列表。没有逐条补丁。

每条只有两字段：

| 字段 | 取值 |
|---|---|
| `content` | 非空短句；同一次提交内不可重复 |
| `status` | `pending`、`in_progress`、`completed` |

成功回执报告三种状态的计数。界面渲染该会话最新一次 `todo/write`。重新打开会话后，回放得到同一份最新列表。

`allowParallelInProgress` 是加载时必填布尔值，没有默认值。`true` 允许多条 `in_progress`；`false` 时出现第二条进行中必须拒绝整次提交。未知字段、空内容、重复内容都拒绝，且不写事件。

清单只属于调用它的那个 Agent 会话。子代理有自己的清单，不能改父清单，父也不能改子清单。没有 Agent 会话的调用拒绝。

### 明确不做

- 不分配稳定 `id`、优先级或 `activeForm`。
- 不建立 `blockedBy`，不认领，不派子代理。
- 不与 Goal、Team 互相同步。时间线插件在上游可以替换待办，那是另一项实验能力，不在本文范围。

### 上游出处

| 事实 | 位置 |
|---|---|
| 条目形状与整表事件 | [docs/subsystems/todo.zh.md](../../../deepseek-harness/docs/subsystems/todo.zh.md) |
| 所有者、并行开关、失败条件 | [packages/todo/tool-todo/README.zh.md](../../../deepseek-harness/packages/todo/tool-todo/README.zh.md) |
| 工具名 `todo_write` | [docs/tool-catalog.zh.md](../../../deepseek-harness/docs/tool-catalog.zh.md) 的 `@deepseek-ai/dsh-tool-todo` |

## R-GL Goal

### 要交付的行为

一个会话至多一个当前目标。它回答「这次长期工作要完成什么」，不回答「清单上第几条」。

持久阶段：

| 阶段 | 含义 |
|---|---|
| `active` | 目标有效 |
| `paused` | 保留目标，停止自动续跑 |
| `blocked` | 因同一障碍停止，并带稳定代码和说明 |
| `complete` | 完成并停止续跑 |

另有进程内激活 `armed` / `disarmed`。它决定驱动器能不能开下一轮，不写入日志。新进程、恢复、fork、`agent/created` 之后，即使持久阶段仍是 `active`，激活也是 `disarmed`，直到人明确 resume。

模型工具：

| 工具 | 作用 |
|---|---|
| `create_goal` | 写入 `objective`，可选正整数 `max_goal_rounds`；省略上限时用部署默认 `256` |
| `get_goal` | 读当前目标，含后续更新所需的 `id` 与 `revision` |
| `update_goal` | `edit`、`pause`、`resume`、`complete`、`blocked` |

`create`、`edit`、`pause`、`resume` 只接受运行时根会话当前轮里的直接人类消息。来源是 `subagent` 的会话不能提供这层权限。`complete` 和 `blocked` 还接受与该目标完全一致的当前 Goal Round。`blocked` 必须带非空 `blocked_reason`；由 Goal Round 发起时，已获准轮数未达到 `blockedAfterConsecutiveRounds`（默认 `3`，最小正整数）则拒绝。难度、不确定或「还有活可干」不是阻塞理由。

`edit` 只改目标和／或轮次上限，不改阶段。`resume` 只在上限仍有余量时接受已停止的目标，或接受 `active` 但未武装的目标，并清掉旧阻塞原因。人用的 `/goal` 还可以 `clear`：当前目标从投影消失，历史事件留在日志。模型的 `update_goal` 枚举不含 `clear`。

已完成的目标可以被新的 `create` 替换。未完成的目标必须先走 edit、pause、resume、block 或 clear，不能直接被另一个目标盖掉。

每次获准变更追加 `goal/change` 全量快照。`clear` 写带修订的墓碑。陈旧 `{id, revision}` 拒绝。

### 续跑

存储和续跑分开。只挂目标服务时不自动开工。

驱动器 `goal-round-driver` 在以下条件同时成立时，向同一会话排入下一轮：目标 `active`、激活 `armed`、Agent 整体空闲、轮次上限未用尽。若子代理服务已装上，还要等该 Agent 仍在推进的后代全部结束。它不按目标拆子代理，也不新开 Agent。

只有真正进入步骤的 goal 来源消息消耗 `roundsStarted`。人类消息和被拒绝的预留不消耗。上限耗尽时记稳定阻塞码 `round-limit`。取消不自动重开一轮：进行中的目标轮在下次空闲时暂停；与该轮无关的取消只解除武装。进程关闭或卸插件只解除武装，目标可保持 `active`。

### 明确不做

- 不做多个并行当前目标。
- 不把 Todo 条目或 Team 任务自动变成 Goal。
- 不把 Ralph 那种「每轮全新子代理、只靠工作区记忆」算进 Goal。上游把该路径放在实验工具 `ralph`。

### 上游出处

| 事实 | 位置 |
|---|---|
| 快照、阶段、激活不落盘 | [docs/subsystems/goal.zh.md](../../../deepseek-harness/docs/subsystems/goal.zh.md) |
| 每会话一个、默认 256 轮、恢复后不自动续 | [packages/goal/goal/README.zh.md](../../../deepseek-harness/packages/goal/goal/README.zh.md) |
| 工具权限与阻塞下限 | [docs/tool-catalog.zh.md](../../../deepseek-harness/docs/tool-catalog.zh.md) 的 `@deepseek-ai/dsh-tool-goal`；配置字段 `blockedAfterConsecutiveRounds` 在 `packages/goal/tool-goal/src/index.ts` |
| 人用 `/goal clear` | [packages/goal/command-goal](../../../deepseek-harness/packages/goal/command-goal) |
| 同会话续跑、先等后代再开轮 | [packages/goal/goal-round-driver/README.zh.md](../../../deepseek-harness/packages/goal/goal-round-driver/README.zh.md) |

## R-TM Team 与 DAG

### 边界

子代理树就是 Team。身份、发现、`send_message`、`interrupt_agent`、`wait_agent` 仍属于普通子代理控制，不因为有任务板而改变。Team 只增加可选的共享任务板。

上游原要求新根会话默认关闭；本地已按2026-12-04用户决定改为无已存模式时默认开启，显式false关闭，已存选择不覆盖，见[本地设计](../designs/D-TM-001-team-task-dag.md)。根可以保存 `team/mode`。关闭后再准备的步骤不再露出 Team 工具和提示，已有任务和子代理保留。后代使用活着的根的选择。历史名册 `team/member` 只供旧日志解码，不授予分配权。历史邮箱不再投递。

任务事件 `team/task` 只写在根会话。一条任务是完整快照：

| 字段 | 含义 |
|---|---|
| `id` | `task-<n>`，安全整数范围内递增，不复用 |
| `revision` | 从 1 起，每次获准变更加 1 |
| `subject` / `description` | 标题与验收说明；标题有长度上限，说明有较大上限 |
| `status` | `pending`、`in_progress`、`completed`、`deleted` |
| `ownerId` / `ownerName` | 分配时记下的会话与当时的 Agent 路径；未分配则没有 |
| `blockedBy` | 必须先完成的任务 id 列表 |
| `writeScopes` | 工作区相对路径前缀，只作重叠提示 |

`deleted` 留在日志里供回放，不占用 `maxTasks`（默认 `256`），也不出现在列表。未删除任务数达到上限时，创建失败，错误 `TEAM_TASK_LIMIT`。

### DAG

DAG 不是可单独开关的产品。它就是全部未删除任务的 `blockedBy` 边。

写入时整图必须满足：

- 边指向未删除任务。
- 不指向自己，不重复，不形成环。
- 违反时分别对应缺失、重复、环；环的错误码是 `TEAM_TASK_DEPENDENCY_CYCLE`。

读时才计算：

```text
ready = status 为 pending，且 blockedBy 中每一项的 status 都是 completed
```

因此 `in_progress` 和 `completed` 的 `ready` 为假。依赖尚未完成时：

- `claim` 拒绝，`TEAM_TASK_BLOCKED`，修订不变。
- Lead 把任务 reassign 给某人同样拒绝。
- 卸掉负责人的 reassign 仍可把任务放回 `pending`。

`writeScopes` 与其他进行中任务的路径前缀重叠时，只在 `pending` 和 `in_progress` 的视图里给出 `writeScopeWarnings`。警告不阻止认领，也不授予写文件权。完成或删除后不再报重叠。

删除仍被其他未删除任务依赖的任务时拒绝，`TEAM_TASK_HAS_DEPENDENTS`。这条拒绝在任务板实现里，上游说明没有单独写成用户文档段落。

完成某任务不会认领下游，不会发消息，也不会启动下游负责人。下游只是在下次有人读取时变成 `ready`。

### 谁可以改

| 动作 | 谁 | 前置 |
|---|---|---|
| 创建 | 活着的 Team 成员 | 得到无主 `pending`；依赖在创建时就校验 |
| `claim` | 调用者自己 | 当前无主或已是自己，且 `pending` 且 `ready` |
| `release` | 所有者或 Lead | 仅 `in_progress`，回到无主 `pending` |
| `edit` | 所有者或 Lead | 改标题、说明或写入范围中的至少一项 |
| `set_dependencies` | 所有者或 Lead | 用新的完整 `blockedBy` 替换旧边 |
| `complete` | 所有者或 Lead | 仅 `in_progress` |
| `reopen` | 所有者或 Lead | 仅 `completed`，回到无主 `pending` |
| `reassign` | 仅 Lead | `pending` 或 `in_progress`；目标是根或可达的可继续后代 |
| `delete` | 所有者或 Lead | 没有未删除的下游 |

他人已拥有时，另一成员 `claim` 得到 `TEAM_TASK_ALREADY_CLAIMED`。非所有者且非 Lead 得到 `TEAM_TASK_UNAUTHORIZED`。修订不符得到 `TEAM_TASK_STALE_REVISION`。已删除任务上的变更得到 `TEAM_TASK_DELETED`。

中断后代只停它当前轮，不改任务归属，不丢已经接纳的消息。

### 模型怎么看全局

`team:policy` 是固定说明，不含当前图。模型用：

| 工具 | 读到什么 |
|---|---|
| `team_task_list` | 未删除任务，创建顺序；可按 `status`、`owner`、`unowned`、`ready` 过滤；默认 50 条，最多 100 |
| `team_task_get` | 一条的最新视图 |
| `team_task_create` / `team_task_update` | 提交后的最新视图 |

视图在快照字段之外带 `ready` 和 `writeScopeWarnings`。给模型时用 Agent 名放在 `owner`，没有名字才用会话 id。列表和读取不追加任务事件。

成员是否正在跑，看 `list_agents`。`running` 表示有轮次，不表示任务完成或失败。浏览器 `agentTeam` 投影给会话面板，不进入模型输入。

刷盘失败或无人确认时，任务可能已经可见，错误为 `TEAM_TASK_PERSISTENCE_UNCONFIRMED`。调用方先重新读取，再决定是否重试。已追加的记录不能靠取消撤回。

### 明确不做

- 不维护第二套成员名单来授权。
- 不把任务更新持久化成每人一条收件箱消息。
- 不因为任务就绪就启动空闲负责人。
- 不把写入范围做成锁。
- 不把 TUI `/tasks` 的 `job_id` 显示成 `task-<n>`。

### 上游出处

| 事实 | 位置 |
|---|---|
| 快照、视图、投影 | [docs/subsystems/agent-team.zh.md](../../../deepseek-harness/docs/subsystems/agent-team.zh.md) |
| 默认关闭、认领条件、等待不被任务打断 | [packages/team/agent-team/README.zh.md](../../../deepseek-harness/packages/team/agent-team/README.zh.md) |
| 模型策略与四个工具 | [packages/team/tool-agent-team/README.zh.md](../../../deepseek-harness/packages/team/tool-agent-team/README.zh.md) |
| 工具字段 | [docs/tool-catalog.zh.md](../../../deepseek-harness/docs/tool-catalog.zh.md) 的 `@deepseek-ai/dsh-tool-agent-team` |
| 树即 Team，任务完成与 Agent 生命周期分开 | [.agents/notes/implemented/architecture/2026-10-19-team-task-board-inbox.zh.md](../../../deepseek-harness/.agents/notes/implemented/architecture/2026-10-19-team-task-board-inbox.zh.md) |
| `wait_agent` 只看自己的收件箱 | [.agents/notes/implemented/simplification/2026-10-29-inbox-only-agent-wait.zh.md](../../../deepseek-harness/.agents/notes/implemented/simplification/2026-10-29-inbox-only-agent-wait.zh.md) |
| 无环、缺边、重复边 | `packages/team/agent-team/src/task-graph.ts` |
| 认领、重指派、删除依赖者 | `packages/team/agent-team/src/task-board.ts` |
| `ready` 的纯函数 | `packages/team/agent-team/src/task-view.ts` |

## 和本地已有能力的接缝

| 已有能力 | 与本文的关系 |
|---|---|
| [D-SA-001](../designs/D-SA-001-local-delegation.md) 子代理 | Team 复用它的树、启动回执和完成通知。任务板不把原工具调用改回「等子答案」 |
| 本地深度 1、活跃子默认 8 | Team 的上游分配可以指向任意深度的可继续后代。本地若仍限制深度 1，Lead 只能把任务分给直接子代理；这是范围收窄，要在将来的 D 里写明 |
| [D-JB-001](../designs/D-JB-001-in-process-jobs.md) 与 `/tasks` | Job 是后台命令。Todo、Goal、Team 都不读取、不停止 Job |
| `/agents` | 继续表示 Agent 是否在跑。任务负责人是否做完，以任务 `status` 为准 |

## 验收时必须能分开的场景

后续 AC 至少要能独立证明这些事，不能用一个「计划成功」概括：

1. Todo 整表替换后，旧条目不再出现；非法提交后日志仍是上一份合法列表。
2. 子代理的 Todo 与父会话的 Todo 互不覆盖。
3. 恢复进程后，`active` 的 Goal 仍在，但不会自己开下一轮。
4. 子代理调用 `create_goal` 被拒绝，且父会话目标不变。
5. 子代理仍在跑时，Goal 驱动器不开下一轮；子代理都停稳且目标已武装后才开。
6. 两个队友同时用同一修订认领，只有一个成功。
7. reviewer 任务 `blockedBy` coder 任务时，coder 未完成前 reviewer 的 `claim` 失败；reviewer 这个 Agent 仍可以先结束。
8. coder 任务完成后，没有人 `send_message` 时，空闲的 reviewer 不被拉起。
9. 任务板关闭工具之后，已写下的任务仍能从根日志回放。
10. `/tasks` 的列表里不出现 `task-<n>` 或 Goal。

## 建议的后续拆分

实现时再写设计与功能清单，不在本文登记进度。建议按存储边界拆，避免一个设计同时拥有三种日志：

| 未来设计主题 | 覆盖 |
|---|---|
| 单会话 Todo | R-TD |
| 单会话 Goal 与同会话续跑 | R-GL |
| 可选 Team 任务板及其 DAG | R-TM |

每份设计要写明相对上游的范围收窄，尤其是子代理深度、人用 `/goal` 是否进入 CLI／TUI，以及 Team 默认是否关闭。
