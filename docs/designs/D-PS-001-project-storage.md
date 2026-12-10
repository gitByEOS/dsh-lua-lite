# D-PS-001 项目级会话与附件存储

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 退出后可直接查根任务、子派发及各自过程；父子结算、工具取消和附件引用有可验证的持久边界 |
| 技术背景 | Cursor仅参考项目／会话目录，不推断其内部协议；DSH固定基线为`4b399c39a6d1479cd84ca591b4d7c88e24d38a96`，采用会话事件、持久句柄、flush、查询与附件服务分层 |
| 目标边界 | 本地项目SQLite、一级父子记录、恢复、附件与显式导出；不导入上游或Cursor历史，不交付Shell、TUI、多级、备份或同步。子续聊规则见 [D-SA-002](D-SA-002-continuable-subagents.md)，这里只保存恢复所需记录 |

## 关联功能

[持久化](../features/persistence.md)、[应用接口](../features/application.md)、[命令行](../features/cli.md)

## 架构设计

### 单一事件真源与服务边界

**保留项目SQLite布局，对齐DSH的会话事件与持久化服务，不把存储扩成另一套Agent业务库。** `session`定义事实及派生消息；`session-persistence-sqlite`实现存储；查询、附件、导出消费同一份事实。JSONL只供显式导出，不与SQLite双写为两套运行历史。

| 服务 | 职责 | 不负责 |
|---|---|---|
| `session` | 只追加事件、会话序号、消息与状态的纯投影 | SQL、物理文件、第二份权威消息表 |
| `session_persistence` | `create/open/stat/list/flush`；逐会话句柄`read/append/flush/close` | Agent恢复策略、模型或工具执行 |
| `session_checkpoint_policy` | 模型／工具副作用、持久事实发布及关闭前的耐久屏障 | 新的预算、重试或调度框架 |
| `session_query` | 根子归属、会话事实和公开视图；活跃／历史读用同一规则 | 为查询建立Agent、修改历史 |
| `attachment` | 不可变字节对象发布、引用校验及读取 | 遍历整个工作区、自动保存文件版本 |
| `session_export` | 单水位根子日志和引用附件导出 | 写回历史、充当备份或通信渠道 |

业务规则与投影由Lua插件提供，Python只提供受限SQLite、锁、目录同步、字节对象与原记录读取。存储连接及写句柄不交给模型或普通工具worker；可信装配不是恶意插件沙箱，宿主仍校验句柄归属、访问类型和路径。不新增Python历史业务内核、Outbox服务、RequestReplayEngine或持久AgentManager，不修改`lua/cordis/`。

```text
入口 → Lua会话追加／纯投影 → 持久化插件接纳事件
                                   ↓
                         必要flush／同库批次提交
                                   ↓
                发布持久事实 → 模型／工具／父后续轮

历史查询 → 同一查询规则 → 只读句柄 → 已提交事件／附件
```

### append、flush与可见性

| 边界 | 明确含义 |
|---|---|
| `session.append` | 校验并接纳有序事实，更新可重建的进程内投影；不等同于SQLite COMMIT |
| 句柄`append` | 接纳连续事件批次；同提供方后续读至少见该前缀，可合并物理写入；不单独承诺崩溃后保留 |
| `flush` | 确认此前已接纳事实持久化，失败必须阻断其后的模型／工具副作用；关闭写句柄也执行此屏障。同一串行提供方对已确认且无新增提交的前缀不重复物理同步；新 COMMIT 标记待确认，只有同步成功才清除，失败仍结果未知 |
| 公开持久事实 | 本地渠道与历史订阅只发布已确认提交的事实；可组提交后原序发布，不要求逐事件fsync |
| 实时预览 | 可合并、可丢失，不进入持久事件；不能据预览判断历史已提交 |
| 同库多会话批次 | 仅为既定父子原子保证使用；一次宿主事务包含子结束及父待消息，提交前对读者整体不可见 |
| 同会话原子批次 | D-CP-001 的摘要、表面替换与成功结束作为一个批次提交，读者不能见部分成功；开始锁单独持久化，事务内不等待摘要模型 |

对齐上游的`append/flush`接口，但本地“公开持久事实已耐久”强于上游进程内`session/event`接纳通知，二者不能混称。模型请求前、顶层工具副作用前、终态公开前及应用关闭前均确认相应前缀；普通中间事实允许批量刷写。发布失败可以从已提交游标补读，不能改写或伪造结果。

SQLite事务内只执行有限数据库操作，不运行Lua、不等待模型、工具或审批。I/O任务由受管执行通道承载，取消等待者须先确认已启动事务的结算；无法确定COMMIT结果时拒绝继续使用该写句柄，不自动重发或退回内存。

### 配置与项目布局

目标配置通过`ApplicationSpec.project_home`显式指定存储home，省略为`~/.dsh-lua`；库不隐式读取进程环境。CLI从`DSH_LUA_HOME`读取后显式传入，未设用同一默认值，避免同一配置在库和渠道产生两种解释。

`workspace`保持可省略：有路径时绑定其规范绝对路径；省略时进入同一home内唯一的“不绑定工作区”项目，元数据`workspace_path=null`，不使用当前cwd猜路径，也不开放工作区文件工具。不同home隔离，根会话分别拥有身份；同一home的该项目仍受项目级写锁约束。没有工作区不等于回退内存，历史查询不要求原工作区仍存在。

```text
$DSH_LUA_HOME/                         私有目录，默认~/.dsh-lua
  projects/
    .registry.lock                    登记项目，不长期持有
    .staging/<project_id>/            新项目发布前暂存
    <工作区路径斜杠换成横线>/
      .writer.lock                    稳定文件，关闭后不删除
      state.sqlite3                   项目元数据、会话header与事件
      <根 session_id>/                这条根会话的目录
        subagents/<子 session_id>/   这条根的子会话；另一条根在旁边的目录里
      state.sqlite3-wal / -shm         SQLite运行文件，可能不存在
      assets/sha256/<前两位>/<摘要>   不可变附件对象
      agent-transcripts/<root_id>/<export_id>/
        manifest.json                 本地格式、共同水位及文件摘要
        <root_id>.jsonl
        subagents/<child_id>.jsonl
        assets/sha256/<前两位>/<摘要>
      .staging/                       未发布对象和导出
```

| 事项 | 约束 |
|---|---|
| 项目登记 | home登记锁内查已发布项目绑定，未登记才按工作区绝对路径发布目录：去掉开头的分隔符，斜杠换成横线。`/Users/bole/Lotsa/DiamondSpins` 的目录名是 `Users-bole-Lotsa-DiamondSpins`。目录名与库内ID一致。没有工作区时目录名是 `unbound`。同名已被另一路径占用时加路径摘要。已有元数据不可读则拒绝，不另建历史。兄弟项目正处在排他窗口时，扫描最多等待一秒再读元数据；等不到才拒绝，不让另一个工作区因此登记失败。根会话目录用根标识；子会话目录放在它所属根的 `subagents` 下 |
| 路径别名 | 对存在目录解析规范路径，符号链接别名归同一项目；无workspace用唯一空绑定，不与真实目录重合 |
| 工作区变动 | 不猜迁移；重命名不接管旧历史，同路径后来换内容仍属同一路径绑定；本任务不提供搬迁或导入 |
| 写入权 | 非阻塞项目独占锁覆盖写入／恢复生命周期，第二写入者报占用；锁文件不删除，取得锁后校验仍为同一文件对象 |
| 只读 | `open(..., "read")`不登记、不建库、不持写锁、不恢复；SQLite只读模式不使用会忽略活跃WAL的immutable设置 |
| 版本与安全 | WAL、`synchronous=FULL`、外键、`user_version`；未知格式或损坏拒绝，不重置；home／目录私有，文件0600，拒绝路径逃逸及可替换的非预期对象 |
| 同步保证 | 文件与目录发布均确认同步；macOS验证fullfsync及目录同步，指令能设置不等于断电保证已经验收 |

### 会话目录与子会话标识

一个工作区是一个项目，里面可以有多条根。每条根是一颗星：若干子会话都指向这一条根，子会话不能再挂子会话。库里的关联是 `root_session_id` 和 `parent_session_id`。目录把同一颗星放在一起，和导出目录、`~/.cursor/projects/<工作区>/agent-transcripts/<根>/subagents/` 一致：

```text
projects/Users-bole-Lotsa-DiamondSpins/
  state.sqlite3
  <根 A>/
    subagents/<子 A1>/
    subagents/<子 A2>/
  <根 B>/
    subagents/<子 B1>/
```

宿主第一次创建子会话时分配新的十六进制标识，深度为 1。`root_session_id` 是所属根，`parent_session_id` 必须是这条深度为 0 的根。同一个父轮次、同一个工具调用只登记一个子会话。续聊沿用这个子标识，只换新的 `turn_id` 和 `run_id`。父会话的 `subagent/catalog` 与子会话的 `subagent/descriptor` 必须写下同一个子标识。按根读取时只取出这一颗星。

事件、附件和父子完成通知仍进这一份 `state.sqlite3`。会话目录只标出这颗星，里面不放第二份事件库。

### 最小存储模型

以下是逻辑约束，不将每个业务名词冻结成物理表：

| 记录 | 必需约束 | 真源关系 |
|---|---|---|
| 项目元数据 | 单行project_id与workspace绑定、schema版本 | 部署绑定，不参与Agent生命周期 |
| 会话header | session_id唯一；父session／turn／call来源唯一；根、子同项目 | 保存身份、直接父、树根、创建标签和一次性子标识，不恢复宿主Task |
| 会话事件 | 项目event_id单调递增；session/seq唯一且单会话连续；只追加 | 任务、派发原文、完整工具调用／结果、助手正文、请求、收件箱及终态均从此读取 |
| 必需索引 | 创建来源、调用结算来源、通知run／父来源唯一 | 可从事件重建；重复来源须核对原payload，不用忽略冲突吞掉不一致 |
| 附件引用 | 事件内保留消息块顺序与重复项；对象按摘要寻址 | 字节去重，不将重复图片的引用去重；可有可重建反向索引 |

不预设`turns/invocations/activations/completion_deliveries/messages/model_requests`各有一张权威表；turn、activation、批次、列表、inbox均折叠原事件。必要查询索引不能另有与事件独立推进的业务状态。SQLite只存逻辑日志即可，不为fork引入Segment链、旧格式迁移或Windows后端分支。同会话上下文切换仍写这份事件日志，不另建分段稿，方案见 [D-CP-001](D-CP-001-same-session-context-switch.md)。

session.seq由会话接纳分配，持久句柄校验连续前缀；项目event_id在提交时分配并映射回原事实。单会话按seq补读，父子树按event_id；过滤造成的项目号跳跃不是丢事件。当前实例`observe`传输cursor仍独立命名，不能拿它当跨进程持久游标。

### 父子完成与持久收件箱

启动工具结果仍为activation回执，子最终答案不覆盖原call_id；父正常turn可以早于子结束。子会话header和创建事实须先确认，才启动子I/O及发布对应启动回执；登记后、回执前崩溃的记录也要能保守恢复。

```text
子工作完成 → 资源清理 → 同事务追加子activation结束＋父inbox待消息
                                              ↓ 提交确认
                            活跃名额释放 → 父原有调度接纳
                                              ↓
                          追加inbox认领＋有来源输入 → 父下一步／新turn
```

待消息就是父会话中的持久inbox事实，不是独立Outbox任务。以`(run_id,parent_session_id)`标识唯一完成插入，接纳／取消也通过inbox事件记录并折叠；不先清空内存再写库。子activation终态与待消息同一项目事务，前者event_id更小；已经结束的子turn可以在更早事务中存在，不能误把turn终态和activation终态当同一条事实。

父接纳时，inbox认领和模型可见输入形成一个批次，重复恢复不重复认领。关闭中的父不唤醒新模型轮次，取消待输入也保留有来源事实。跨记录原子提交和持久唯一通知是本地既定增强，不是上游best-effort通知已具备的保证；存储替换件须明确支持同库多会话批次，否则不能用于此持久backend。

普通工具继续按实际结算顺序追加结果，模型按批次原call_id顺序看到结果；同一调用来源最多一个持久终态，取消后的迟到返回不再追加第二个。唯一通知不等于模型或外部副作用恰好执行一次。

### 读取、恢复与重放

| 操作 | 行为 |
|---|---|
| 只读查询 | 同一`session_query`按项目与session查询根任务、父派发原文、子过程和来源；不创建Agent或worker、不持久修复、不调用模型 |
| 显式恢复 | 取得项目写锁后，仅加载用户所选根及其已登记子关系；按语义修复未闭合事实，不扫描修复其他根 |
| 恢复次序 | 先按 D-CP-001 闭合所选树内孤立压缩开始，不撤销已提交替换；再按未结算工具→未结束子turn→子activation及父inbox→尚未结束根turn修复；保持已知成功结果、原启动回执和所有已结束turn |
| 未知结果 | 记录过工具启动但未持久收到结果时标结果未知；未记录启动则明确未开始；恢复不自动重发模型或工具，也不重新授予旧审批／能力 |
| 后续输入 | 修复不自动唤醒父计费；用户显式提交新的根turn时接纳尚待消息及新输入。子会话保留 descriptor／catalog，可用 `send_message` 续聊；`start_turn` 仍不接受子 id |
| 重复恢复 | 已闭合日志不再新增结算／通知；只读查询不伪造持久closers，本地先展示真实未完状态，不为模拟上游读视图另加一套修复器 |

历史业务仍由Lua查询服务解释，不新建`open_project_history`式Python投影／恢复框架。只读入口仅装配查询所需服务，不启动执行提供方；嵌入／CLI调用同一服务，查询与运行不是两套业务规则。

为避免第二套消息派生规则，精确输入重建使用现有`model_input`的**一份私有完整请求记录**：在实际发送边界保存已定消息、工具定义、裸模型名／effort／max_context等实际选项、provider续接材料和有序附件引用；公开帧只是该记录的脱敏投影。不再同时存`model_requests`表、另一份请求快照或照搬上游request/header状态机。同会话上下文切换见 [D-CP-001](D-CP-001-same-session-context-switch.md)，辅助摘要与切换后普通请求均各自只存这一份 `model_input`，用 `purpose` 区分，不新增请求快照表。辅助调用仍受发送前耐久屏障约束。

该记录须在发模型请求前确认持久化；保存快照不代表网关收到或执行过请求。工具调用的完整原文和助手结果在本步骤立即记录，不能依赖下一次请求才补全。重建时存储只读原语按事件键取原记录、以附件原字节替换引用，返回已定字段；不运行Lua、模型、工具或后来的插件配置，不在Python重新派生消息。此操作是数据读取，不新增ReplayEngine；不承诺重新执行得到同样回答，也不保存鉴权头或令牌。

### 附件与导出

附件同卷暂存→校验长度／SHA256→文件同步→无覆盖发布→同步目标及新建祖先目录→引用事件提交。已有摘要对象先校验再复用；发布失败零引用，允许无引用遗留，不自动GC。已引用对象缺失、长度或同长度摘要不符时，读取、导出和重放都明确失败并指出对象，不退回纯文本或跳过附件冒充完整。

用户附图和工具`read_image`共用持久对象服务，保留已通过的JPEG／PNG、原字节、顺序、重复项及数量／大小限制。附件持久化不引入WebP／GIF、图片归一化／resize或自动把HTML等工作区文件登记成附件。

显式导出从同一SQLite只读快照有限收集根子事件、请求记录、引用集合及event_id水位，超过显式配置上限拒绝，不指定没有依据的上游默认64MiB。释放读事务后写临时目录、验证字节／清单、同步文件及各层目录，再同卷原子发布并同步父目录；发布前失败无可见新导出，发布后无法确认则报告结果未知与可能路径，禁止自动重试。

manifest记录本地格式版本、项目／根ID、共同水位、文件长度与摘要；根及子JSONL为规范逻辑日志，不要求和上游线格式兼容。原文和请求私有字段可能包含用户数据，导出目录默认私有；凭据始终不入库不导出。只读导出可以写新的导出目录，但不能写state库或触发恢复；workspace不自动打包，导出不是数据库备份，不支持JSONL写回运行库。

### 上游对齐与有意差异

比较对象仍为固定提交，以下只有源码核对，没有把上游动态持久化测试算已通过：

| 行为 | 上游依据 | 本地边界 |
|---|---|---|
| 事件与句柄 | [Session](../../../deepseek-harness/packages/core/session/src/index.ts)、[持久定义](../../../deepseek-harness/packages/session/session-persistence/src/index.ts)、[句柄](../../../deepseek-harness/packages/session/session-persistence/src/handle.ts) | 对齐append／flush与单一事件真源；公开持久帧先确认耐久为本地更强约束 |
| 副作用屏障 | [checkpoint-policy](../../../deepseek-harness/packages/session/session-checkpoint-policy/src/index.ts) | 模型／工具前flush，不把每条事件强制成一次fsync |
| 状态与查询 | [projection](../../../deepseek-harness/packages/session/session-projection/src/index.ts)、[query](../../../deepseek-harness/packages/session-query/session-query/src/index.ts) | 纯fold与同一查询语义，不移植全文搜索／Web路由／持久cache框架 |
| 子收件箱与修复 | [inbox](../../../deepseek-harness/packages/core/agent-loop/src/inbox.ts)、[repair](../../../deepseek-harness/packages/core/session/src/repair.ts)、[子通知](../../../deepseek-harness/packages/subagent/subagent/src/manager.ts) | inbox事件复用；项目内跨会话原子及唯一恢复为本地增强。恢复只加载所属树，不通过 `start_turn` 续聊子；`send_message` 可唤醒原可继续子 |
| 项目和租约 | [SQLite](../../../deepseek-harness/packages/session/session-persistence-sqlite/src/sqlite.ts)、[lease](../../../deepseek-harness/packages/session/session-persistence-sqlite/src/lease.ts) | 上游共享库／逐会话写租约；本地每项目库／项目单写者保留。项目目录名来自工作区路径 |
| 附件 | [AttachmentStore实现](../../../deepseek-harness/packages/attachment/attachment-local/src/index.ts) | 对齐内容寻址与独立服务，保留本地格式及原图范围 |
| 导出 | [archive](../../../deepseek-harness/packages/session-query/session-log-export/src/archive.ts) | 上游逐会话流式ZIP无manifest，允许missing清单；本地共同水位、原子目录、manifest及缺损拒绝为有意增强 |

上游sdk-minimal默认装JSONL持久化＋checkpoint-policy，SQLite是另一个提供方；不能把仅跑sdk-minimal视为验证其SQLite或本地项目事务。

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| JSONL真源或与SQLite同步双写 | 跨会话完成无法依赖跨文件原子性，双写没有唯一失败裁决 |
| 每个会话单独建库 | 根子完成和同水位导出需要不必要的跨库协调。会话目录只标这颗星，事件仍在项目库 |
| 同一项目里根与子的目录平级 | 路径上看不出子会话属于哪条根。写锁仍锁整个项目目录 |
| 独立业务状态表、Outbox或ReplayEngine | 重复表达事件已有状态，增加另一套转移和恢复规则 |
| Python重新实现历史投影与恢复 | 绕开Lua业务服务，运行与查询会形成维护分叉 |
| 没有workspace时自动退回内存 | 隐藏存储语义变化；空绑定项目可以保留原嵌入能力 |
| 复制上游Segment、fork及旧格式兼容路径 | 当前范围没有对应行为，不为物理实现一致引入无消费者分支 |
| 附件自动GC、历史导入、备份还原、跨机同步 | 各自需要独立的数据保留与恢复协议；导出不能冒充备份 |

## 不变量与约束

- 已提交事件只追加；一次调用最多一个结算，已结束父turn和成功启动回执不被恢复覆盖
- 子activation结束与父待消息原子可见；资源清理先于完成发布，树排空确认不早于清理
- 预览、内存接纳、持久提交三个边界分开；持久失败停止推进，无内存成功兜底
- 只读不修复；显式恢复只处理所属树，不启动模型／工具，不以进程退出推断副作用已回滚
- 对象先持久发布再提交引用；已引用对象缺损明确失败，不回退或静默跳过
- 家目录私有且与workspace分离，只支持具备同卷发布与进程锁的本地文件系统；不据库文件路径推断读取授权

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-11-24 | 方案确认 | 保留SQLite，仅借鉴Cursor目录，不读正文或导入数据 |
| 2026-11-30 | 修订 | 按DSH事件／持久句柄／checkpoint分层收敛，保留项目事务与导出的明确差异，不引入权威业务状态表 |
