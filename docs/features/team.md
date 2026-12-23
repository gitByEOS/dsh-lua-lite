# 团队任务板

## 概述

| 字段 | 说明 |
|---|---|
| 业务目标 | 一棵子代理树共享一块可选任务板，用 `blockedBy` 表示必须先完成谁 |
| 边界 | Team默认开；无已存`team/mode`的根在执行准备时按`defaultEnabled`初始化，包括旧根，已有选择不覆盖。显式false关闭；只读历史不初始化。`--disable-team-mode` 带上后已存 true 也关掉。任务板在根会话，DAG就是`blockedBy`，`ready`只在读时计算；子代理深度1，TUI `/tasks`仍是Job。Lua承担业务，Python只做平台原语 |
| 关键概念 | `team/mode`、根上的 `team/task` 完整快照、`blockedBy`、读时 `ready`、修订、Lead 与所有者 |

## 功能清单

| 状态 | F 编号 | 可观测结果（主体在触发条件下产生） | design |
|---|---|---|---|
| ✓ | F-TM-002 | 根会话保存开启的 `team/mode` 后，活着的后代沿用该选择，后续准备步骤向成员露出 Team 工具和团队提示 | D-TM-001 |
| ✓ | F-TM-003 | 根会话把 `team/mode` 关掉后，再准备的步骤不再露出 Team 工具和团队提示，已有子代理仍留在树上 | D-TM-001 |
| ✓ | F-TM-004 | 团队工具已经不再露出时，此前写在根会话里的任务仍能从根日志回放出来 | D-TM-001 |
| ✓ | F-TM-005 | 回放带有历史 `team/member` 或历史邮箱的旧日志时，名册只被解码，不因此得到分配权，历史邮箱不再投递 | D-TM-001 |
| ✓ | F-TM-006 | 活着的 Team 成员创建任务且依赖合法时，根会话追加一张无主 `pending` 的完整快照，`id` 为尚未用过的 `task-<n>`，`revision` 为 1，并记下当时写入的 `blockedBy` | D-TM-001 |
| ✓ | F-TM-007 | 未删除任务数已经达到 `maxTasks`（默认 256）时，创建失败，错误为 `TEAM_TASK_LIMIT`，不追加事件；`deleted` 不占这个额度，不出现在列表，但仍留在根日志 | D-TM-001 |
| ✓ | F-TM-008 | 创建或 `set_dependencies` 写入的 `blockedBy` 指向不存在或已删除的任务、指向自己、出现重复或形成环时，整次拒绝且修订不变；成环的错误为 `TEAM_TASK_DEPENDENCY_CYCLE`，缺失与重复各自拒绝 | D-TM-001 |
| ✓ | F-TM-009 | 模型或界面读取任务，或刚提交成功拿到返回时，才看到 `ready`：只有 `status` 为 `pending` 且 `blockedBy` 每一项都是 `completed` 时为真，`in_progress` 和 `completed` 为假；该字段不写回日志，列表和读取不追加 `team/task` | D-TM-001 |
| ✓ | F-TM-010 | 任务尚未就绪时，调用者 `claim` 被拒绝，错误为 `TEAM_TASK_BLOCKED`，该任务修订不变 | D-TM-001 |
| ✓ | F-TM-011 | 任务尚未就绪时，Lead 把该任务 `reassign` 给某人被拒绝且修订不变；卸掉负责人的 `reassign` 仍把任务放回无主 `pending` 并增加修订 | D-TM-001 |
| ✓ | F-TM-012 | reviewer 任务的 `blockedBy` 含有尚未 `completed` 的 coder 任务时，reviewer 的 `claim` 失败；reviewer 这个 Agent 仍可以先结束 | D-TM-001 |
| ✓ | F-TM-013 | 任务已有别的所有者时，另一成员 `claim` 得到 `TEAM_TASK_ALREADY_CLAIMED`，修订不变 | D-TM-001 |
| ✓ | F-TM-014 | 两个队友用刚读到的同一修订同时 `claim` 同一任务时，只有一个成为所有者 | D-TM-001 |
| ✓ | F-TM-015 | 调用者对当前无主或已属于自己、且 `pending` 又已就绪的任务执行 `claim` 时，任务变为该调用者的 `in_progress`，记下当时的会话和 Agent 路径，修订加 1，根会话追加完整快照。`owner` 写成调用者自己的名字或会话时同样成功；写成别人得到 `TEAM_INVALID_ARGUMENT`，修订不变 | D-TM-001 |
| ✓ | F-TM-016 | 非所有者且非 Lead 执行 `release`、`edit`、`set_dependencies`、`complete`、`reopen` 或 `delete` 时得到 `TEAM_TASK_UNAUTHORIZED`；修订与刚读到的不一致时得到 `TEAM_TASK_STALE_REVISION`，较新快照保持不变；对已删除任务变更得到 `TEAM_TASK_DELETED`；三种拒绝都不改修订、不追加事件 | D-TM-001 |
| ✓ | F-TM-017 | 所有者或 Lead 对 `in_progress` 任务 `release` 时，任务回到无主 `pending`，修订加 1，根会话追加完整快照 | D-TM-001 |
| ✓ | F-TM-018 | 所有者或 Lead 执行 `edit` 且至少改动标题、说明、写入范围之一时，根会话追加完整快照，修订加 1 | D-TM-001 |
| ✓ | F-TM-019 | 所有者或 Lead 执行 `set_dependencies` 且新的完整 `blockedBy` 通过整图校验时，旧边被这张新快照替换，修订加 1 | D-TM-001 |
| ✓ | F-TM-020 | 所有者或 Lead 对 `in_progress` 任务 `complete` 后，该任务变为 `completed`；下游不被认领、不收到消息、不被启动；没有人 `send_message` 时，空闲的下游负责人不被拉起；下游是否就绪要等下次读取 | D-TM-001 |
| ✓ | F-TM-021 | 任务板发生变更时，正在 `wait_agent` 的调用者不因此结束等待，自己的收件箱不出现一条隐式任务消息，空闲 Agent 也不因此被拉起 | D-TM-001 |
| ✓ | F-TM-022 | 所有者或 Lead 对 `completed` 任务 `reopen` 时，任务回到无主 `pending`，修订加 1，根会话追加完整快照 | D-TM-001 |
| ✓ | F-TM-023 | 非 Lead 不能 `reassign`；只能对 `pending` 或 `in_progress` 任务做；目标只接受根，或该根之下深度为 1 的直接可继续子代理；指定某人的 `reassign` 成功后，任务状态为 `in_progress`，并记下目标会话与当时的 Agent 路径，修订加 1 | D-TM-001 |
| ✓ | F-TM-024 | 所有者或 Lead 删除没有未删除下游的任务后，该任务变为 `deleted`，离开列表且不再占用 `maxTasks`，根日志仍保留它；仍被其他未删除任务依赖时拒绝，错误为 `TEAM_TASK_HAS_DEPENDENTS`，修订不变 | D-TM-001 |
| ✓ | F-TM-025 | 任务的 `writeScopes` 与其他 `in_progress` 任务的工作区相对路径前缀重叠时，只有该任务处于 `pending` 或 `in_progress` 的视图带 `writeScopeWarnings`；警告不阻止 `claim`，也不授予写文件权；该任务完成或删除后不再报告重叠 | D-TM-001 |
| ✓ | F-TM-026 | 模型调用 `team_task_list` 时得到未删除任务，顺序为创建顺序，可按 `status`、`owner`、`unowned`、`ready` 过滤，默认 50 条、最多 100 条；`owner` 使用 Agent 名，没有名字才用会话 id | D-TM-001 |
| ✓ | F-TM-027 | 模型调用 `team_task_get` 时得到这一条的最新视图；`team_task_create` 与 `team_task_update` 在提交成功后返回最新视图 | D-TM-001 |
| ✓ | F-TM-028 | 注入模型的 `team:policy` 是固定说明，里面没有当前任务图 | D-TM-001 |
| ✓ | F-TM-029 | 观察者从 `list_agents` 或 `/agents` 看到的 `running` 只表示该 Agent 有轮次，不表示任务完成或失败；中断后代只停止它的当前轮，不改任务归属，不丢已经接纳的消息 | D-TM-001 |
| ✓ | F-TM-030 | 刷盘失败或无人确认时，调用方得到 `TEAM_TASK_PERSISTENCE_UNCONFIRMED`，该任务可能已经可见；取消不能撤回已追加记录；调用方先重新读取，再决定是否重试 | D-TM-001 |
| ✓ | F-TM-031 | 有任务板之后，子代理的发现、`send_message`、`interrupt_agent`、`wait_agent` 仍与原来相同；子代理收工只产生既有完成通知，不把任务改成 `completed`，原来的 `subagent` 工具调用也不是等待子答案 | D-TM-001 |
| ✓ | F-TM-032 | 用户打开 TUI `/tasks` 时，列表仍是本进程后台 Job，不出现 `task-<n>`；任务板不读取、不停止这些 Job | D-TM-001 |
| ✓ | F-TM-033 | 模型自报自己是根或 Lead，或伪造会话来源时，任务板仍按活着的调用方判定；没有活着的 Team 成员身份的调用不能改任务 | D-TM-001 |

| ✓ | F-TM-034 | 无已存模式选择的根在首次执行准备时默认开启，根及后代可见四个任务工具和固定使用说明，无需装配文件 | D-TM-001 |
| ✓ | F-TM-035 | 显式defaultEnabled=false时，无模式选择的根不提供团队工具或提示；已存true／false不被默认配置覆盖 | D-TM-001 |
| ✓ | F-TM-036 | 无模式选择的旧根执行续轮时按当前默认初始化一次，只读历史查询不追加模式或任务事件 | D-TM-001 |
| ✓ | F-TM-037 | 团队开启时，同一会话连续两次对话请求都以同一段固定说明开头；后一次完整包含前一次的消息，说明不占末尾。空说明不插入。说明仍不写入会话 | D-TM-002 |
| ✓ | F-TM-038 | `forceDisabled` 为 true 时，无模式根不提供团队工具；已存 true 的根在准备步骤写成关闭，随后不再露出团队工具 | D-TM-003 |

## 状态解释

已有`status`是任务归属状态，不新增重复字段：`completed`为已完成，`in_progress`为已认领，`pending`按依赖分为可认领和等待依赖。认领、分配、Agent有活轮均不能证明任务真实启动。现有事实不含任务失败、心跳、尝试身份，不推断故障根因、超时或重跑集合。工作台仅读公开快照，见[Agent工作台](agent-workbench.md)。

## 退役清单

编号只增不减、不复用；同因可合并范围，原要求由 Git 追溯，退役不计通过。

| 退役标号 | 退役原因 |
|---|---|
| F-TM-001 | 用户改为默认开启；原默认关闭要求由F-TM-034–036替代，原文由Git追溯 |

## 阻塞延后

| 功能或依赖 | 阻塞原因 | 解除条件 |
|---|---|---|
| — | 无 | — |

## 明确不做

| 排除事项 | 排除原因 |
|---|---|
| 单独的 DAG 模块、独立调度器、按就绪拉起负责人 | DAG 就是未删除任务的 `blockedBy`。完成不拉起下游 |
| 第二套成员名单，或用历史 `team/member` 授权 | 活着的子代理树就是 Team。历史邮箱不再投递 |
| 把任务更新持久化成每人一条收件箱消息 | 任务变更不结束 `wait_agent`。要别人接着干，另发 `send_message` |
| 把 `writeScopes` 做成锁或写文件授权 | 写入范围只在视图里给出重叠提示 |
| 把 TUI `/tasks` 改成任务板，或把 `job_id` 显示成 `task-<n>` | `/tasks` 仍是本进程后台 Job |
| 浏览器 `agentTeam` 会话面板，或把该投影送进模型输入 | 本地入口没有这块面板。模型只看工具视图和固定 `team:policy` |
| Python 任务板业务或插件缺失时的 Python 兜底 | 业务在 Lua。Python 只提供嵌入和平台原语 |
| 把本地子代理放宽到任意深度后再分配 | 深度 1 是既有范围收窄。Lead 只能分给根和直接子代理 |
| 用任务完成改写子代理启动回执或完成通知 | 任务 `status` 和 Agent 生命周期不是同一件事 |
