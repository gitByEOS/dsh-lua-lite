# 验收契约：子代理

> 功能来源：[子代理](../../docs/features/subagents.md)；设计：[D-SA-001](../../docs/designs/D-SA-001-local-delegation.md)
> TASK-010实例内有效切片已安装wheel验收并由优菈第五轮Pass；恢复与退役条款不计通过。每轮先核对切片锚点再运行真实worker／CLI，pytest使用`--import-mode=importlib`。当前全量门禁仍不完整，不宣称首版发布通过。

## 有效验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-SA-006 | F-SA-010 | 子代理发出的委派被拒绝并且未创建孙会话 | 集成：假子模型提交委派，检查其工具结算及会话关系 | `tests/integration/test_subagents.py` | `test_ac_sa_006` |
| AC-SA-007 | F-SA-005 | 子代理的越权能力请求未进入执行器 | 集成：父会话可读工作区文本但子有效策略不允许；假子模型触发真实Lua工具，在宿主能力执行器验证无调用，不新增grant表 | `tests/integration/test_subagents.py` | `test_ac_sa_007` |
| AC-SA-009 | F-SA-014 | 恢复不会重新调用子模型 | TASK-011：恢复中断委派后，以子模型调用捕获器确认未重新发送请求 | `tests/integration/test_subagents.py` | `test_ac_sa_009` |
| AC-SA-010 | F-SA-007 | 子模型仍被屏障挂起时，父下一次模型请求已含启动回执 | 安装版嵌入：首批发subagent，保持子模型未结束，检查父tool结果为activation/name而不是子答案；父继续发普通工具 | `tests/integration/test_subagents.py` | `test_ac_sa_010` |
| AC-SA-011 | F-SA-007 | 原创建调用键查到唯一子会话、显式任务与宿主分配身份 | 安装版嵌入：通过正式application查询，核对子ID／来源；子只见prompt、不含父历史，伪造或重复来源不会覆盖会话 | `tests/integration/test_subagents.py` | `test_ac_sa_011` |
| AC-SA-012 | F-SA-008 | 父运行中接纳子完成通知，不改写原启动回执 | 安装版嵌入：控制父步骤与子终态屏障，核对清理后通知进入父后续步骤，原call_id结果仍为启动回执，通知带子与run来源 | `tests/integration/test_subagents.py` | `test_ac_sa_012` |
| AC-SA-013 | F-SA-008、F-SA-009 | 父idle后，子完成通知唤醒新的父turn | 安装版嵌入：先让父正常结束而子仍在途，再结束子；检查新父turn ID、仅一次通知、未重开旧turn，子不因父正常终态取消 | `tests/integration/test_subagents.py` | `test_ac_sa_013` |
| AC-SA-014 | F-SA-010 | 默认活跃8；第9项拒绝且没有子会话，清理释放后可再启动 | 安装版嵌入：挂起8个本地activation，核对第9个明确错误，释放一个并确认清理后新建成功，不存在累计16上限 | `tests/integration/test_subagents.py` | `test_ac_sa_014` |
| AC-SA-015 | F-SA-010 | 并发争最后名额只有一个成功，子收尾未完成时名额不归还 | 安装版嵌入：容量设1，用创建与清理屏障交错调用，核对唯一子及活跃峰值，拒绝不启动模型 | `tests/integration/test_subagents.py` | `test_ac_sa_015` |
| AC-SA-016 | F-SA-011 | 根普通工具未结束时，子真实工具可推进，启动回执不占worker | 安装版嵌入：模型／能力各1、worker2；根真实Lua已发能力请求但能力未持有时挂屏障，观察子同插件工具结束后才释放根，核对容量峰值 | `tests/integration/test_subagents.py` | `test_ac_sa_016` |
| AC-SA-017 | F-SA-009 | 中断父当前Agent不等于排空已发布子activation | 安装版嵌入：父和子均在途，仅interrupt父，核对父轮取消而子继续；再显式停止来源后代，验证只收敛匹配项，不误杀同级或别树 | `tests/integration/test_subagents.py` | `test_ac_sa_017` |
| AC-SA-018 | F-SA-009、F-SA-012 | 整树关闭包括已登记未开跑子，清理完成前不释放根 | 安装版嵌入：创建登记后挂屏障，与drain交错；核对零新增子I/O、取消不是泛化failed，所有pending／子清理结束后关闭才返回 | `tests/integration/test_subagents.py` | `test_ac_sa_018` |
| AC-SA-019 | F-SA-011 | 等模型槽可被取消，获槽与关闭竞争不泄漏或多还许可 | 安装版嵌入：占唯一模型槽、让子排队并中断／关闭；再覆盖获槽未发请求窗口，断言网关零新增请求，后续请求可正常拿槽 | `tests/integration/test_subagents.py` | `test_ac_sa_019` |
| AC-SA-020 | F-SA-010、F-SA-013 | 容量／深度拒绝码穿过真实桥接保持可辨认 | 安装版嵌入：经Lua→宿主→Lua触发拒绝，核对结构化state/code；未知异常仍host_operation_failed且无内部文本泄漏 | `tests/integration/test_subagents.py` | `test_ac_sa_020` |
| AC-SA-021 | F-SA-012 | 树等待不在根短暂idle或通知投递窗口提前返回 | 安装版嵌入：在子清理、父通知入箱及父再唤醒间设置屏障，检查wait保持等待，水位稳定后才返回；通知造成的新子也计入复核 | `tests/integration/test_subagents.py` | `test_ac_sa_021` |
| AC-SA-022 | F-SA-008、F-SA-013 | 两树相同call_id或子名不串结果，旧观察结束不丢完成通知 | 安装版嵌入：交错两根及两个应用，查询和停止操作按精确树授权；关闭旧轮观察不取消子，不将通知放入无关句柄 | `tests/integration/test_subagents.py` | `test_ac_sa_022` |
| AC-SA-023 | F-SA-013 | 委派走统一工具生命周期，移除提供方不出现默认兜底 | 安装版嵌入及Lua5.4：同名冲突／撤销与普通工具一致；具名提供方未注册或移除时模型工具不可见，已接纳执行仍收尾；缺必需服务才拒绝就绪，tools.*不能伪造可信后端 | `tests/integration/test_subagents.py` | `test_ac_sa_023` |
| AC-SA-024 | F-SA-014 | 恢复后未结束的activation获得中断事实，已提交启动回执不改变 | TASK-011：从含在途子执行的持久库恢复，按run_id及创建来源查询中断通知和旧回执；不重新运行模型 | `tests/integration/test_subagents.py` | `test_ac_sa_024` |
| AC-SA-025 | F-SA-008 | 子先结束也不会在原批次工具配对提交前插入完成通知 | 安装版嵌入：挂住父同批慢工具，先完成子并清理，检查通知先入收件箱；父接纳通知前原call_id的启动回执已按批次原序提交，旧回执不改写 | `tests/integration/test_subagents.py` | `test_ac_sa_025` |

AC-SA-009保留“不重新调用子模型”的原目标；旧AC-SA-008要求结算委派调用，已退役并由AC-SA-024区分activation中断与启动回执。跨进程、持久唯一投递留TASK-011，不用实例内通知通过它们。

## 可继续子代理验收（D-SA-002）

先核对以下切片锚点，安装wheel运行真实模型／worker／CLI；未实现、skip或缺失不算通过。上游实际入口对照不以静态轨迹代替。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-SA-026 | F-SA-015、F-SA-019 | settle后向原名续聊保留session和历史，生成新run/turn且原回执不变 | 安装版：先委派并wait，再send_message到原名；检查两轮子请求、独立activation与父通知及原创建来源，名称不能复用覆盖 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_026` |
| AC-SA-027 | F-SA-016 | 忙碌子安全接纳多消息，消息回执先于执行，工具配对完整 | 屏障挂住子模型与工具，父并发发两消息；核对messageId唯一、seq顺序、下一步骤完整输入，无两个并行turn或重复activation | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_027` |
| AC-SA-028 | F-SA-017 | 双进程冷恢复同子历史、原权限及待输入，不自动重发旧副作用 | 首进程委派、产生成功工具及待消息后终止；次进程先resume根零请求，再显式send_message，核对子session原历史、旧run唯一中断、仅新run执行与旧工具次数 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_028` |
| AC-SA-029 | F-SA-018 | 一次性、缺/坏descriptor及无效父catalog明确拒绝 | 装配仅start provider及损坏持久关系，send_message拒绝；模型零请求、零新增activation、旧库不被重写成可续模式；根start_turn对子仍拒绝 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_029` |
| AC-SA-030 | F-SA-018 | 自发、跨树、跨项目消息和伪造来源拒绝 | 两根相同子名及显式子ID，核对真实发送者与树，错误无消息副作用及历史泄漏，合法同树兄弟/lead可送达 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_030` |
| AC-SA-031 | F-SA-018 | 只读子续聊/恢复不能被父或应用升级权限 | 首轮父workspace-write、子read-only，续聊与新应用write配置后子写工具仍拒绝且文件不变；权限事实沿原descriptor及可信宿主边界 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_031` |
| AC-SA-032 | F-SA-019 | 活跃容量按当前activation计，忙碌发信不重复占槽，settle后可复用 | 容量1挂子，发多消息保持一槽，另子拒绝；清理屏障前不释放，settle后原子续聊或新子可准入；保留原20秒SA014回归 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_032` |
| AC-SA-033 | F-SA-020 | 发信取消/目标interrupt/树关闭与接纳竞争不丢已确认消息 | 在接纳前、持久化后、自然settle和新run创建屏障交错；接纳前零写，接纳后保持队列，取消只控所属turn，stop_tree拒绝新消息并回收资源 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_033` |
| AC-SA-034 | F-SA-020、F-SA-017 | 原provider卸载后合法子仍可继续，不走创建准备 | 首次spawn后撤销provider，send_message仍复用descriptor和同session；未新增子及prepare调用，一次性仍拒绝；缺必需业务服务不兜底 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_034` |
| AC-SA-035 | F-SA-015、F-SA-017 | 子自身压缩后再续聊和冷重放得到相同表面 | 子产生工具历史并明确超限，完成后再send_message和新进程恢复；核对摘要与原子输入、call_id、图片及原文日志，父表面不复制给子 | `tests/integration/test_continuable_subagents_extended.py` | `test_ac_sa_035` |
| AC-SA-036 | F-SA-016、F-SA-019 | 子给lead/兄弟送信，完成通知不重复closing正文，CLI来源脱敏 | 模型调用send_message，检查{messageId}工具结果、source及父新turn；真实CLI一请求多activation保持唯一result、原文不泄漏base64/令牌/provider私有 | `tests/integration/test_continuable_subagents_extended.py` | `test_ac_sa_036` |
| AC-SA-037 | F-SA-017、F-SA-016 | 持久化失败/未知不返回假messageId或继续模型 | 在descriptor/catalog/activation及inbox批次提交注入故障，独立读者只见合法前缀；不自动重发，新进程按已提交事实幂等恢复 | `tests/integration/test_continuable_subagents.py` | `test_ac_sa_037` |
| AC-SA-038 | F-SA-015、F-SA-019 | DSH与本地实际发布入口对同一续聊任务行为一致 | 真实上游SDK/CLI及本地安装CLI共用回环：先subagent再send_message，核对原子身份/历史、接纳回执及最终答案；另进程恢复仅对两端支持的公开入口验证，不伪造trace | `tests/integration/test_continuable_subagent_parity.py` | `test_ac_sa_038` |
| AC-SA-039 | F-SA-018 | 只读父不能被插件配置提成可写子，被拒创建不能冷恢复执行 | 安装包：父 read-only、subagent 配置 workspace-write；创建工具 permission_denied 且子模型 0；无子会话/目录/descriptor，或仅有 activation_rejected 时新进程 send_message 失败且零新模型；无 forbidden.txt，容量 1 的再次创建仍是 permission_denied | `tests/integration/test_continuable_subagent_creation_ceiling.py` | `test_ac_sa_039_creation_ceiling_rejects_before_persist` |

## 三态权限补充验收（TASK-016）

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-SA-040 | F-SA-018、F-PM-003 | 三乘三父子创建上限在落盘和占额前拒绝越权 | 安装包参数化三档父／子：read-only→write/full、write→full拒绝且零子模型、无descriptor/catalog；合法同档和降档成功，容量可再次使用 | `tests/integration/test_permission.py` | `test_ac_sa_040` |
| AC-SA-041 | F-SA-018、F-PM-003 | 真新进程续聊不扩大原目标权限 | 原read-only／write子换full应用后核对实际命令效果与原descriptor | `tests/integration/test_permission.py` | `test_ac_sa_041` |
| AC-SA-042 | F-SA-018、F-PM-003 | 新低档宿主拒绝执行原full目标 | 独立进程恢复后向原full子发信，检查执行拒绝、零模型及原descriptor未变 | `tests/integration/test_permission.py` | `test_ac_sa_042` |

## 子代理模型指定透传（D-SA-003）

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-SA-043 | F-SA-021 | 开启 model_selection 后未成对 provider/model、单独 reasoning_effort 拒绝；成对时子模型请求携带透传字段，全省略时不携带 | 安装 wheel：`model_selection` 开/关 overlay；多步父模型调用 subagent 与 Script 捕获子请求字典 | `tests/integration/test_subagents.py` | `test_ac_sa_043` |

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-02 | AC-SA-043 | 通过 | 非可编辑 wheel；`tests/integration/test_subagents.py::test_ac_sa_043` PASSED，0 skip |

041中的新宿主拒绝结果拆入042，保留旧编号和原要求。上述说明仅覆盖本轮新增040–042，不改历史记录。SA模块仍有退役AC-SA-001–005、008失联，全模块门禁不因此放行。2026-12-02 同一非可编辑 wheel 重跑 AC-SA-029、030、031、039，7 项 PASSED，0 skip；加上 040–042 后，F-SA-018 的关联 AC 均已通过。旧执行行不改写。

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-02 | AC-SA-040 | 通过 | 非可编辑wheel；`tests/integration/test_permission.py::test_ac_sa_040` 全部参数PASSED，0 skip。JB/PM模块门禁已通过；SA退役失联仍在 |
| 2026-12-02 | AC-SA-041 | 通过 | 非可编辑wheel；`test_ac_sa_041` 全部参数PASSED，0 skip。不以旧031代替 |
| 2026-12-02 | AC-SA-042 | 通过 | 非可编辑wheel；`test_ac_sa_042` 全部参数PASSED，0 skip。不以旧041复合结果代替 |

原 AC-SA-006–025继续验证原义；默认spawn的新agent-message前缀与可续能力由新AC表达，不将原一次性拒绝断言删除，改为明确的一次性provider夹具。

### TASK-015必跑补充节点

| 关联 AC | 脚本 | 测试名 | 必须保留的证据 |
|---|---|---|---|
| AC-SA-035、036 | `tests/integration/test_continuable_subagents_extended.py` | `test_ac_sa_035`、`test_ac_sa_036` | 压缩后同session再次开轮与真实新进程冷重放；真实CLI唯一result及来源脱敏 |
| AC-SA-038 | `tests/integration/test_continuable_subagent_parity.py` | `test_ac_sa_038` | 实际DSH发布SDK/CLI与本地CLI，首次续聊及双端冷恢复，原child session与新activation、原记忆、真实工具回执；上游模型渲染文字与内部messageId结构分开核对 |
| AC-SA-027、033 | `tests/integration/test_continuable_subagents_concurrency.py` | `test_continuable_target_waits_for_explicit_signal`（admission_release／activation_closing） | 无新存储提交时锁释放仍唤醒，closing中消息等待清理后新run，不直接报busy、不丢消息 |
| AC-SA-030、031、033、036 | `tests/integration/test_continuable_subagents_messaging.py` | `test_ac_sa_033_model_sender_cancel_preserves_admission`、`test_ac_sa_030_same_tree_siblings_and_lead_omit_duplicate_closing`、`test_ac_sa_031_read_only_sibling_wakes_original_write_without_permission_upgrade` | 发送者取消前零接纳、提交后消息保持且安全消费；兄弟及lead真实工具回执、完成通知去重；原只读/写子各保持创建权限 |
| AC-SA-039 | `tests/integration/test_continuable_subagent_creation_ceiling.py` | `test_ac_sa_039_creation_ceiling_rejects_before_persist` | 只读父加可写配置时创建在落盘和占额前拒绝；真实新进程 resume 后再 send_message 不能跑起该目标或写出 forbidden.txt |

新增测试名虽共用既有AC语义，也必须纳入整项执行；只匹配主表函数不算覆盖完整。

## 退役验收：原文保留，不执行、不改义复用

| AC 编号 | 原关联功能 | 原验收项目 | 原验收手段 | 原验收脚本 | 原测试名 | 退役原因与替代 |
|---|---|---|---|---|---|---|
| AC-SA-001 | F-SA-001 | 父会话可按原委派调用 ID 查到保存该任务的子会话 | 集成：假模型发出委派，按父调用 ID 查询子会话，检查保存的任务 | `tests/integration/test_subagents.py` | `test_ac_sa_001` | 新异步入口与关联由AC-SA-011覆盖，旧协议不续用 |
| AC-SA-002 | F-SA-001 | 父模型收到子代理已提交的答案，结果对应原委派调用 ID | 集成：假子模型返回固定值，检查父模型下一次请求中的工具结果 | `tests/integration/test_subagents.py` | `test_ac_sa_002` | 原调用仅返回启动回执；由AC-SA-010、AC-SA-012替代 |
| AC-SA-003 | F-SA-002 | 根工具和委派在同一批中启动，子代理调用同一 Lua 插件后整批完成 | 集成：模型与能力许可各一个、Lua worker 两个；用根工具的 Lua 阶段屏障保持根调用进行但不持能力许可，观察子工具结算后才释放根工具 | `tests/integration/test_subagents.py` | `test_ac_sa_003` | 不再等待子终态结束父批次；由AC-SA-010、AC-SA-016替代 |
| AC-SA-004 | F-SA-003 | 根轮次的取消终态在已启动子轮次的取消终态之后提交 | 集成：挂起假子模型，取消根轮次并保留子轮次收尾屏障，验证根轮次在释放屏障前无终态，再按提交观察顺序断言 | `tests/integration/test_subagents.py` | `test_ac_sa_004` | 单Agent interrupt与树drain不同；由AC-SA-017、AC-SA-018替代 |
| AC-SA-005 | F-SA-004 | 超出根轮次累计委派预算的调用被拒绝且没有关联子会话 | 集成：预算设为一并提交第二次委派，按第二次调用 ID 查询拒绝结果和子会话关系 | `tests/integration/test_subagents.py` | `test_ac_sa_005` | 不增加必需累计预算；由AC-SA-014、AC-SA-015替代 |
| AC-SA-008 | F-SA-006 | 恢复后，未结算的委派调用获得中断终态 | 集成：从含已登记未结算委派的独立持久库恢复，按原调用 ID 检查中断结算 | `tests/integration/test_subagents.py` | `test_ac_sa_008` | 原调用已是成功启动回执，不能恢复时改写；由AC-SA-024替代 |

历史锚点`test_ac_sa_001`至`test_ac_sa_005`及`test_ac_sa_008`保留为退役映射，不要求新增同名空测试，不删除旧AC来降低门禁缺失数。当前feat-verify仍按全部编号扫描，退役也显示失联；首版发布前须在TASK-013明确有效／退役适用范围并验证门禁规则，保留退役清单但不把它计为通过。本轮不修改门禁代码，也不据此放行发布。

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-02 | AC-SA-009／024 | 阻塞，未执行 | 源码与真实进程准备夹具已有，保留模型零调用与原启动回执不变断言；全量247项38失联、SA匹配37/43，未运行产品验收，F-SA-014维持×；见[TUI前核验](../../docs/upstream/tui-readiness.md) |
| 2026-11-24 | 原模块全部 | 未执行 | 规划阶段，尚无子代理或测试实现 |
| 2026-11-27 | AC-SA-001–005、AC-SA-008 | 文档退役，非通过 | 对齐DSH启动回执／异步通知，旧阻塞式语义不再作为实现目标，原文和编号保留 |
| 2026-11-27 | AC-SA-006–007、009–025 | 文档阶段未执行 | 当时仅修订文档；后续代码与验收记录如下，恢复009／024仍归TASK-011 |
| 2026-11-27 | AC-SA-006–007、010–023、025 | 安装包切片通过，优菈Pass | 同一冻结标尺下第5轮独立完整回归171项、41子测试通过；本任务22个AC全部匹配（含AP011–012、CL027–029），全库77/140匹配、63失联、0幽灵。6组Lua5.4与全部语法通过，40份资源与wheel／源码逐字一致 |
| 2026-11-27 | 优菈第1–4轮 | Fail，均已返工复验 | 修复子公开续轮覆写身份／权限，以及创建启动、身份返回、Lua登记前宿主尚无记录三窗口提前停止；第4轮修复范围过宽误等同轮普通可信工具，第5轮按父session/turn/call精确选择，保留所有原失败复现与新回归 |
| 2026-11-27 | 优菈第5轮 | Pass，仅TASK-010 | 五份独立复现均符合原预期；wheel SHA256 `92987cec3b63c1d0daad645a43eb8aa83a472831b32ede5e4453417198a36b40`，主日志`/var/folders/tk/v9rhdgr9509_1xpsntfggzq80000gn/T/dsh-lua-task010-mindrg1j/qa-fifth-full-tests.log`；未测真实网关／长期压力，不放行011持久与首版门禁 |
| 2026-11-27 | 本地spawn双端动态对照 | 实际发布入口切片通过 | 上游隔离构建`dsh --profile sdk-minimal --patch`装配三委派插件，SDK显式session/wait；本地安装CLI；同回环夹具均4请求、父先收到activation回执再释放子，最终`final-answer010`，两端退出0。原始stdout／requests在同验收目录，不声明远程、续聊、恢复或完整上游等价 |
| 2026-11-27 | AC-SA-009、024 | 未执行 | TASK-011持久恢复；不得以内存取消或完成通知替代 |
| 2026-12-01 | AC-SA-026–039 | 优菈复验 Pass，仅 TASK-015 | 安装包独立复现：只读父加 workspace-write 配置时 catalog 为 0、子模型 0、工具 permission_denied；真新进程 write 应用恢复后 send_message 为 agent_not_found，无 forbidden.txt。可写父仍可创建可写子。全量 380 项、172 子测试、Lua 5.4 八文件通过。wheel `1ed6562089c1d393ffa170ebd2c6a35f8cd235bc71b2430a61a2686dfd513ddf`。39 历史失联不放行首版 |
