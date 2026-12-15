# 任务计划
按[四项核心诉求](core-requirements.md)递进。进程内后台任务完成前不领取 TUI。本文件只记队列状态。一次只领取一项；中途交接或派发写入 [task_progress.md](task_progress.md)。上游 DSH 仅作只读对照。

## 未领取
- [ ] TASK-013: 对照上游并执行首版全部验收，确认嵌入与独立渠道发布边界

## 进行中
- [ ] TASK-012: 实现独立 TUI 输入、视图模型与结构化审批
  - 轮次1：工具结果是 `⏺ 名字(展示)` 和 `⎿`。Bash diff 与 `edit_file` 补丁自行上色。标准错误用失败色。运行底带仍写「工具」；<dirs:docs;lua;src;tests;>

## 已完成
- [x] TASK-033 [06b0157]: 可写档按平台放行临时目录
  - 轮次1：macOS 同时允许 `/tmp` 实路径和每用户临时目录，Linux bwrap 只挂容器内 `/tmp`，只读档不放行；<dirs:docs;src;tests;>
- [x] TASK-027 [21c7c59]: 支持受边界约束的技能和规则符号链接
  - 轮次1：技能目录名、技能文件及规则文件按落点读取，越界和搜索根链接仍拒绝；<dirs:docs;src;tests;>
- [x] TASK-028 [21c7c59]: 在模型请求中单独展示技能目录
  - 轮次1：每步分段附上规则、团队说明和中文技能摘要；技能正文按需读取，禁用技能不可被模型调用；<dirs:docs;lua;src;tests;>
- [x] TASK-029 [7518687]: 从模型规则说明中剥离 YAML 头
  - 轮次1：成对的 YAML 头不注入，保留规则正文；未闭合的头照原样保留；<dirs:docs;src;tests;>
- [x] TASK-030 [38ce919]: 前台 Bash 到期后转为后台任务
  - 轮次1：默认等待 120 秒，上限 600 秒；到期返回任务标识并更换前台 Shell，登记失败则取消原命令；<dirs:docs;lua;src;tests;>
- [x] TASK-031 [1bea822]: 团队任务领取允许显式指定本人
  - 轮次1：`claim` 接受调用者本人的名字或会话标识，拒绝指定他人且不改变修订；<dirs:docs;lua;tests;>
- [x] TASK-032 [57ab296]: 工作台日志段满时封存并续写
  - 轮次1：日志段满后开启下一段，CLI 不因段满终止，超大单帧仍拒绝；验明跨段序号重复、结束后下载报错，未修；<dirs:docs;src;tests;>
- [x] TASK-026 [ec73901]: CLI 按工作区加载技能，工作台显示本轮读过的技能
  - 轮次1：CLI 用 read_skill 读取工作区技能，工作台列出本轮读过的名字；<dirs:docs;lua;src;tests;>
- [x] TASK-025 [ec73901]: 历史列表和工作台名单显示会话标题，不改项目标识
  - 轮次1：历史列表和工作台名单显示第一条输入标题，项目标识和目录名不变；<dirs:docs;src;tests;>
- [x] TASK-024 [ec73901]: 工作台答复工具审批和 ask_user，无人值守的 CLI 仍拒绝待审
  - 轮次1：工作台用 reply-fd 代答审批和提问，没有管道的 CLI 仍拒绝待审并作废提问；<dirs:docs;lua;src;tests;>
- [x] TASK-018 [aadabfe]: TUI 前功能验收与上游能力调研
  - 2026-12-03：用户授权两列退役清单、同因合并、Git追溯及官方扫描仅排除退役项；CL／PM／PS／AP／SA现行125/125、退出0后，新非可编辑wheel[cli]安装版30个AC共42项通过、0skip、56.68秒，范围14个F标✓；上游固定基线23条路径只读复核通过。原失败与诊断保留，待用户复核；全仓另20项失联不放行首版，不含TUI／双端动态等价／Linux bwrap。本轮未提交推送
- [x] TASK-001 [b74f25a]: 实现 Lua Cordis 的 Context、逐服务隔离与依赖注入基础
  - 轮次1：用独立根和逐服务作用域实现 Context 解析，明确必需与可选依赖，不提前实现 Fiber 生命周期；<dirs:docs;lua;tests;>
- [x] TASK-002 [b74f25a]: 实现 Fiber 激活、可撤销注册与依赖者先卸载
  - 轮次1：用 Fiber 持有服务与可撤销效果，待依赖就绪再激活，退场先结算依赖者再释放提供方；<dirs:docs;lua;tests;>
- [x] TASK-003 [b74f25a]: 实现五种事件分派及顺序、过滤和错误语义
  - 轮次1：按接收者谓词选择同根监听器并在调用前重验准入，保留五种分派的顺序、短路与错误结算；<dirs:docs;lua;tests;>
- [x] TASK-004 [b74f25a]: 实现 profile、bundle、overlay 装配及有序更新
  - 轮次1：用有序覆盖生成候选装配，校验后关闭准入并等待旧代租约结算，再按 Fiber 依赖释放和激活；<dirs:docs;lua;tests;>
- [x] TASK-006 [b74f25a]: 建立 Python 嵌入与 Lua 协程桥接，独立打开和关闭应用
  - 轮次1：重建安装版 wheel 验证公开嵌入入口、10 项 Python 单测、4 组 Lua 回归及语法检查，产品门禁另计；<dirs:README.md;docs;lua;tests;>
- [x] TASK-007 [b74f25a]: 以 Lua 插件贯通轮次、模型、会话与权限，输出可观察流
  - 轮次1：交付 Lua 轮次、模型流、实例内会话、许可与人工审批，独立安装包 22 项测试及 4 组 Lua 回归通过，全量门禁仍缺 75 个锚点；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-008 [b74f25a]: 接入发布 CLI 的文本流与 JSONL，验证真实管道中的首帧和退出
  - 轮次1：安装版命令接入回环模型、文本与 JSONL，真实管道首帧、中断和写出超时通过，全量门禁仍缺 69 个锚点；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-005 [b74f25a]: 实现上游插件对账和实际发布入口的行为对照门禁
  - 轮次1：隔离构建同提交上游发布入口，双端回环验证单轮文本，5 项切片契约及相关 17 项测试通过，不推进首版发布水位；<dirs:README.md;docs;lua;scripts;src;tests;>
- [x] TASK-009 [b74f25a]: 实现 Lua 工具注册、独立 worker 与同批并行
  - 轮次1：以常驻独立进程池、调用级 Lua state 与模块快照实现默认 10 路可配滚动并发和独立能力许可，按调用 ID 原序回传模型，范围限 F-TL-001–003、005–014 与 F-CL-012；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-010 [8a7ebf8]: 实现一级本地委派、供给预算与父子作用域取消
  - 轮次1：对齐DSH启动回执与异步完成通知，区分Agent树和turn及activation，统一工具执行与独立供给，覆盖来源停止和pending创建竞态，优菈第五轮Pass且安装包171项和41子测试通过，退役与TASK011持久及首版63失联不放行；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-011 [afc51c4]: 实现 Cursor 式项目存储、父子事件事务、附件与导出
  - 轮次1：优菈第四轮Pass，安装包252项且0跳过，换库打开被拒绝且另一份库未改；运行链映射create/open与逐会话句柄，与DSH无第二套生命周期。全量39项失联不放行首版；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-014 [834ec3f]: 实现同会话上下文压缩：请求超窗时压缩旧区间并重试，不新开会话
  - 轮次1：超限恢复已优菈Pass并合并。53个压缩场景、安装包322项及172子测试、Lua5.4七文件通过。窗口阈值预压按 D-CP-001 明确不做，未验证，不用字节估计冒充 token。首版39历史失联不放行；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-015 [e3e9cb2]: 实现可继续子代理的再次开轮与冷恢复；一次性子代理仍拒绝续聊
  - 轮次1：优菈复验Pass。只读父不能被插件配置提成可写子，拒绝发生在落盘和占额之前；被拒目标换可写应用、真新进程恢复后 send_message 为 agent_not_found，零子模型、零文件。可写父仍可创建可写子。安装包380项、172子测试、Lua5.4八文件通过。wheel SHA256 1ed6562089c1d393ffa170ebd2c6a35f8cd235bc71b2430a61a2686dfd513ddf。首版39历史失联不放行；<dirs:docs;lua;src;tests;>
- [x] TASK-016 [e22f81d]: 同批实现后台任务登记、持久 Shell、权限三态，见 [D-JB-003](designs/D-JB-003-jobs-and-shell-batch.md)。活任务与 Shell 随进程结束，不跨重启，不做常驻 server。CLI 默认仍只读；不能离开工作区隔离时不接受 `danger-full-access`
  - 轮次1：JB/PM模块门禁44/44与12/12通过。非可编辑wheel上pytest 121项通过、0跳过；Lua 5.4的jobs、permission、job_ring通过。F-JB-001–007与F-PM-001–003标✓。SA-040–042通过，并重跑SA-029/030/031/039共7项通过，F-SA-018恢复✓。全仓39个历史失联不放行首版。Linux bwrap无实机。wheel SHA256 bd5d569b5bd89d4b78dfe9ddf73bfe6f3abf891ba9f8bdea745ed64259a7699a；<dirs:README.md;docs;lua;src;tests;>
- [x] TASK-017 [c8364dd]: 实现 subagent 模型指定透传骨架与 e2e 测试隔离
  - 轮次1：实现 subagent 模型指定透传骨架 D-SA-003 并将 e2e 测试隔离到 tests/e2e 不进常规门禁；<dirs:docs;lua;src;tests;>
- [x] TASK-019 [e5c6d49]: 工作台从项目库列出已落盘根会话并续跑。只接受该工作区项目库里的根会话，库中没有的标识仍拒绝。不改 CLI `--session`，不猜迁移 UUID 项目目录
  - 轮次1：工作台用已安装 CLI 的 history list 列出该工作区项目库中的根会话并据此续跑；<dirs:docs;src;tests;>
- [x] TASK-020 [e5c6d49]: 模型步骤公开缓存键哈希、请求前缀哈希、本轮是否带路由状态。不写密钥、不写原文，不改写上游返回的缓存读数
  - 轮次1：成功的模型步骤公开缓存键哈希、前缀哈希和路由状态有无，不改上游缓存读数；<dirs:docs;lua;src;tests;>
- [x] TASK-021 [e5c6d49]: 根会话仍有未完成团队任务时，`update_goal complete` 失败且任务状态不变。不自动把未完成任务标完成
  - 轮次1：未完成团队任务时 complete 失败且目标和任务状态都不变；<dirs:docs;lua;src;tests;>
- [x] TASK-022 [e5c6d49]: `create_file`、`edit_file`、`read_image` 接受与 `read_file` 相同的工作区内相对路径。仍拒绝绝对路径、`..`、隐藏段和符号链接
  - 轮次1：新建编辑和读图接受与读取相同的工作区相对路径，父目录必须已存在，符号链接仍拒绝；<dirs:docs;lua;src;tests;>
- [x] TASK-023 [e5c6d49]: 宿主把 `ApplicationError.code` 原样交到工具结果。未知异常仍是 `host_operation_failed` 加异常类名，不带密钥
  - 轮次1：工具结果保留 ApplicationError 原码，未知异常只附加类名不带异常文本；<dirs:docs;lua;src;tests;>

## 远期规划
- [ ] 替换codex-app-server

## 确认不做
- 无通用 Shell、工作区仍 `dir_fd` 隔离时，不把 `--permission-mode` 加成无行为差异的 `danger-full-access`
