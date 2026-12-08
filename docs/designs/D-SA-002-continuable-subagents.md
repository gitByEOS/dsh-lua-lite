# D-SA-002 可继续子代理与冷恢复

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 父代理能继续给已创建本地子代理发送任务，同一子会话保留自身历史；重启后显式恢复所属根，再向原子发送消息 |
| 前置 | D-SA-001 的 Agent／turn／activation、独立会话、启动回执和完成通知；D-PS-001 事件真源与 D-CP-001 压缩重放 |
| 范围 | TASK-015：再次开轮与冷恢复，一次性提供方仍拒绝续聊。不做 fork、远程、多级、活任务跨重启续跑、后台任务或 TUI |
| 状态 | 设计冻结候选，依据 DSH `4b399c39` 源码核验；功能以清单与验收记录为准，未实现不标通过 |

## 关联功能

[子代理](../features/subagents.md)、[应用接口](../features/application.md)、[持久化](../features/persistence.md)

## 对齐 DSH，不另造生命周期

| 上游事实 | 本地映射 | 上游依据 |
|---|---|---|
| provider 有 `prepareContinuable` 选择本地续聊执行，只有 `start` 为一次性 | `subagent:register_provider` 接受同名 provider 描述；`spawn` 注册 `prepare_continuable` 返回空创建资料；一次性扩展继续使用 `start` | `subagent/src/types.ts:330–372`、`subagent-spawn-in-process/src/index.ts:37–53` |
| session 是稳定身份，run_id 是一次驻留期，turn 可多个 | 子 header 创建来源不改；新 activation 写新 run_id；同一 activation 中接纳消息可触发多个 turn | `subagent/src/types.ts:24–25`、`manager.ts:865–898` |
| idle 且无待收消息自然 settle，不是永久占位 | 最后一个子 turn 结束、收件箱为空并经水位复查，清理当前 activation 后归还容量；后续消息创建新 activation，复用旧 session | `manager.ts:987–1052,1093–1122` |
| 后续执行由 manager 管，不再找创建 provider | subagent 服务负责续聊、准入及恢复；descriptor 中 provider 只作持久来源。原 provider 移除后仍可续聊合法 continuable 目标 | `manager.ts:1231–1287` |
| `send_message({agent,message})` 返回 `{messageId}` | 独立 `tool-subagent-control` 消费同一 tools/subagent 服务，回执不等于模型执行或完成 | `tool-subagent-control/src/index.ts:44–85` |
| 父通知在 activation settle 后，而非每个 turn | 保留初始启动回执；每个 run_id 唯一完成及父 pending 通知，不把同一 run 的中间 turn 当完成 | `manager.ts:1119–1151` |

本地持久入箱／父子事务强于上游 best-effort flush 和通知；沿用 D-PS-001，不声称属于 DSH 已有耐久保证。类／服务不引入 Conversation、Job、RunManager、Outbox 或新的恢复框架。

## 模型与嵌入接口

```text
subagent({description,prompt,name}) → {kind:"activation",name}
send_message({agent:"worker-a",message:"继续核验"}) → {messageId}
忙碌目标 → 安全步骤接纳；idle目标 → 新turn
已settle目标 → 复用session建立新activation → 接纳消息
```

| 接口 | 契约 |
|---|---|
| 模型工具 | `send_message` 只收非空 UTF-8 `agent`、`message`，拒绝额外字段；走统一工具许可、call_id、执行及结算，不开放目标权限或执行后端参数 |
| 嵌入调用 | `app.invoke("send_message", {session_id, agent, message})`，session_id 是已接纳的发送者；返回 `{messageId}`，不创建伪根 turn。可信调用方不能绕过树归属或目标模式 |
| 名称解析 | `lead` 为同树根；一级具名子按父持久 catalog 解析，未命中的单段可作 session ID，未命中的斜杠路径明确报名称不存在；随后再次授权，名称不是权限 |
| 发送者 | 同一应用的真实根 Agent，或当前活跃 continuable 子；不接受历史一次性子冒充 live 发送者，不允许自发消息 |
| 接收者 | 同树根、同树 continuable 子；跨树／跨项目／未知／one-shot 目标拒绝，零新模型、零新 activation、零入箱 |
| 公开根入口 | `start_turn(RunInput(session_id=child))` 仍拒绝，不将根身份写进子；继续子只走 send_message 和服务验证，避免子提权 |
| 发现 | 既有 `list_agents/get_delegation/agent_history` 展示稳定子身份、名称、mode、最新run及状态；历史创建来源不被续聊改写。不顺带新增等待／中断模型工具 |

默认 `spawn` 从一次性变为可继续能力；旧一次性边界测试须明确装配仅 `start` 的 provider，不按全局开关伪造模式。已通过旧AC的创建回执、资源和取消含义保留；新行为使用新编号。

## 身份与持久事实

| 数据 | 写入与不变量 |
|---|---|
| 子 header | 初始 parent_session_id／parent_turn_id／parent_call_id／child_turn_id／run_id保持创建事实，只创建一次；不改schema或覆盖唯一创建索引 |
| `subagent/descriptor` | 子日志首次创建时写一次：`mode = continuable / one-shot`、provider、name、创建时 permission_mode；不含凭证、函数或模型可写权限。descriptor 自身属于该子并与header、父catalog双向核验 |
| `subagent/catalog` | 父日志创建事实：child_session_id、name、mode、provider及创建来源。名称占用跨settle保留。名字规则见 D-SA-001，缺名或非法名字在占名额前拒绝。不在仅内存表中另建权威目录 |
| `activation_created` | 每次 materialize 都写当前 run_id、child_session_id、owner_root、创建/续聊调用来源及 permission_mode；`event_key=created:<run_id>`，不能由初始header.run_id派生新运行 |
| `activation_finished`＋父 `inbox_pending` | 以当前 run_id 同库事务提交，保留原创建回执；当前运行通知去重，与旧run通知互不覆盖 |
| agent-message待输入 | 复用 `inbox_pending/inbox_claimed/inbox`，以 messageId 独立去重并保留 sender_session_id、sender_name、target_session_id 与种类；不得只以旧run_id作为全部消息键 |
| 模型表面 | 初始prompt与后续消息按 agent-message 来源投影，不复制父历史／私有provider材料；system身份提示可标明自名及lead，不新增权限 |

所有状态仍从事件折叠，不新增子状态／消息／activation权威表；SQLite正文承载既有事件类型的新增字段。旧会话没有continuable descriptor时不能自动升级，显式按不可续目标拒绝，不新增迁移或兼容路径。

## 收件、执行与自然结束

```text
验证发送者／树／目标 → 占目标准入 → 必要时恢复目标并预留容量
  → 持久inbox待消息 → 返回messageId
       ├→ 目标running：下一安全步骤认领
       └→ 目标idle：scheduled → 新turn
子turn完成 → 仍有待消息：继续本activation
             无待消息：水位复查 → 关闭准入 → 清理
                         → 完成通知事务 → 归还名额
```

| 竞争 | 裁决 |
|---|---|
| 同一目标并发发信 | 目标准入在首次await前认领；消息序由持久seq确定，不产生两个并行turn或重复activation。等待使用既有宿主异步I/O层的目标准入变化generation/event，释放锁和完成清理显式唤醒；不能借存储generation推断锁释放 |
| 宿主重复唤醒 | 目标会话仍有未结束轮次时，`agent_wake` 接受这次唤醒，但不启动第二条 `continue_agent`。该轮次结束后只启动一次；期间多次唤醒合并成这一次。应用关闭时不再启动 |
| 发信与自然settle | 若发信先被接纳，待消息阻止settle；若已进入closing，等旧activation清理后再重新准入新activation，不丢已确认消息 |
| 消息与工具配对 | 只在现有 `accept_inbox` 的安全步骤接纳；不得插入assistant工具调用与结果之间 |
| 取消前后 | 发送者取消只控制接纳前；持久接纳后消息属于目标，不因发送工具返回等待被取消而删除。目标普通interrupt只停当前turn，pending保留可显式唤醒；stop_tree关准入并排空所属活动 |
| 子回报父 | 子可send_message到lead或同树continuable兄弟；给直接父发正文后，settlement通知仍保留状态但省略重复closing正文，沿用上游omitClosingText含义 |
| 活跃预算 | materialize到清理完成占一槽，运行中再发消息不重复占槽，settle后重新唤醒重新占槽。父工具等待的是接纳，不持槽等子结果 |
| 模型资源 | 每个turn沿原独立模型／工具／能力供给，辅助压缩不改变activation所有权；子不交互审批，许可不得超过原创建权限 |

子运行的模型、工具、压缩、取消仍由同一 agent_loop；不另起Python默认执行循环。宿主只预留可信identity、启动新turn、跟踪任务及供给，不判断mode、名称、目录或重写消息。

## 冷恢复与权限

```text
新应用显式恢复所属根 → 仅修复所属树旧未完事实，不自动计费
  → 根发送send_message到原子
  → 验证header＋own descriptor＋父catalog
  → 同session新run_id，重放原messages／权限
  → 原待收消息＋新消息准入 → 新turn
```

| 情况 | 规则 |
|---|---|
| 根已恢复 | 可继续子目录仍能查到；目标尚无活跃activation时只重建目标运行，不再重放父消息、重新通知旧run或扫描其他根 |
| 旧activation未闭合 | 按当前run的已提交事实补interrupted完成通知，旧成功工具不重做；一次完成。恢复本身不发模型，请求明确新消息后才可重新运行 |
| 旧待收消息 | durable未claim消息保持；显式唤醒时可连同新消息接纳。已claim旧输入不自动重发；不以“只接新输入”为由丢弃已确认队列 |
| 原provider卸载 | descriptor合法的continuable仍由服务恢复，不重新调用prepare_continuable；one-shot／缺descriptor／坏descriptor拒绝 |
| 权限 | 创建时有效权限不得超过当前父 turn 的宿主 permission_mode；插件配置不能把只读父提成可写子。超限在写 header、descriptor、catalog、activation 和占名额之前以 permission_denied 失败。已留下 activation_rejected 的创建不再是 continuable，不删历史、不做迁移。已创建子的持久权限仍是续聊上限：后续父或应用的 workspace-write 不能扩大旧只读子，只读发送者也不能降低合法写子。可信宿主启动新 turn 前再校验已登记身份及该上限 |
| 三态扩展 | 权限等级与宿主执行边界由[D-PM-001](D-PM-001-sandbox-presets.md)统一决定；子代理保留原descriptor作为执行上限，不因发送者或新应用配置重写身份与权限事实 |
| 持久故障 | 创建descriptor/catalog/activation必须在子模型I/O前确认；消息接纳先确认持久化，失败或提交未知阻断后续模型，不重发事务，不返回假messageId |
| 应用关闭 | 关准入，取消并等已登记执行／消息准入结算，释放供给及写权；已持久消息不因关闭静默删除 |

## 实现文件与接口

| 层 | 最小改动 |
|---|---|
| subagent Lua | provider能力、创建目录／描述、resolve_name、send_message、自然settle和当前activation身份；不新造manager服务 |
| agent/session Lua | messageId键的待消息、来源投影、同子多turn、独立run完成、描述/目录读取与恢复；复用现有messages及压缩fold |
| 工具插件 | 新 `tool_subagent_control.lua` 注册send_message，backend显式装配；subagent创建工具根据provider能力给出真实描述 |
| agent_loop | 新子消息走既有continue_agent安全接纳；末轮结算交回subagent仲裁，不把每个driver结束直接当activation结束 |
| Python宿主 | 现有child_identity/child_start扩展到已验证session的新运行。`agent_wake` 在没有未结束轮次时，用已登记身份和本次新 turn_id 启动 `continue_agent`；已有未结束轮次则只保留一次待唤醒。完成回调携带当前run。存储仍为受限原语，模式与目录在Lua |

## 验收边界

新 AC-SA-026 起覆盖：同session再开轮、忙碌/并发入箱、自然settle容量、冷恢复/未知副作用、一次性拒绝、同树/跨树授权、权限不升级、取消与关闭、提供方卸载、压缩重放、CLI来源与脱敏、真实DSH入口对照。所有测试使用安装wheel或Lua5.4，不以空锚点放行；完整回归和优菈明确Pass前不完成。

## 评审记录

| 日期 | 结论 | 证据 |
|---|---|---|
| 2026-11-30 | 草稿 | 用户授权先设计并由成员对齐DSH |
| 2026-11-30 | 源码核验修订 | provider.prepareContinuable只参与首次创建、idle自然settle、每activation通知、新run不改旧header，send_message schema及名称授权均按DSH现有服务；动态对照与实现待验收 |
