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
| 2026-11-24 | 原模块全部 | 未执行 | 规划阶段，尚无子代理或测试实现 |
| 2026-11-27 | AC-SA-001–005、AC-SA-008 | 文档退役，非通过 | 对齐DSH启动回执／异步通知，旧阻塞式语义不再作为实现目标，原文和编号保留 |
| 2026-11-27 | AC-SA-006–007、009–025 | 文档阶段未执行 | 当时仅修订文档；后续代码与验收记录如下，恢复009／024仍归TASK-011 |
| 2026-11-27 | AC-SA-006–007、010–023、025 | 安装包切片通过，优菈Pass | 同一冻结标尺下第5轮独立完整回归171项、41子测试通过；本任务22个AC全部匹配（含AP011–012、CL027–029），全库77/140匹配、63失联、0幽灵。6组Lua5.4与全部语法通过，40份资源与wheel／源码逐字一致 |
| 2026-11-27 | 优菈第1–4轮 | Fail，均已返工复验 | 修复子公开续轮覆写身份／权限，以及创建启动、身份返回、Lua登记前宿主尚无记录三窗口提前停止；第4轮修复范围过宽误等同轮普通可信工具，第5轮按父session/turn/call精确选择，保留所有原失败复现与新回归 |
| 2026-11-27 | 优菈第5轮 | Pass，仅TASK-010 | 五份独立复现均符合原预期；wheel SHA256 `92987cec3b63c1d0daad645a43eb8aa83a472831b32ede5e4453417198a36b40`，主日志`/var/folders/tk/v9rhdgr9509_1xpsntfggzq80000gn/T/dsh-lua-task010-mindrg1j/qa-fifth-full-tests.log`；未测真实网关／长期压力，不放行011持久与首版门禁 |
| 2026-11-27 | 本地spawn双端动态对照 | 实际发布入口切片通过 | 上游隔离构建`dsh --profile sdk-minimal --patch`装配三委派插件，SDK显式session/wait；本地安装CLI；同回环夹具均4请求、父先收到activation回执再释放子，最终`final-answer010`，两端退出0。原始stdout／requests在同验收目录，不声明远程、续聊、恢复或完整上游等价 |
| 2026-11-27 | AC-SA-009、024 | 未执行 | TASK-011持久恢复；不得以内存取消或完成通知替代 |
