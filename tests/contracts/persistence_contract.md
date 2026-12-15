# 验收契约：持久化

> 功能来源：[持久化](../../docs/features/persistence.md)；设计：[D-PS-001](../../docs/designs/D-PS-001-project-storage.md)
> 先运行`feat-verify check`，失联即停止，不进入测试执行。门禁通过后按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后，使用`python -m pytest --import-mode=importlib`运行表中节点；缺失、skip或阻塞均非通过。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-PS-001 | F-PS-001 | 两个进程经规范路径和符号链接并发首次打开同一工作区，取得相同项目 ID | 集成：独立进程持同一临时 home，用屏障同时登记 | `tests/integration/test_persistence.py` | `test_ac_ps_001` |
| AC-PS-002 | F-PS-001 | 另一工作区的会话列表不含原项目的会话 | 集成：从两个临时工作区通过公开查询读取已有历史 | `tests/integration/test_persistence.py` | `test_ac_ps_002` |
| AC-PS-003 | F-PS-002 | 首个宿主仍持有写锁时，第二个宿主申请写入返回项目占用错误 | 集成：独立进程握手确认首宿主持锁，再从第二个宿主申请写入 | `tests/integration/test_persistence.py` | `test_ac_ps_003` |
| AC-PS-006 | F-PS-004 | 首次补读后、开始等待前提交事件，订阅仍恰好交付该事件一次 | 集成：在追读交接点用屏障控制写入，检查单会话序号 | `tests/integration/test_persistence.py` | `test_ac_ps_006` |
| AC-PS-007 | F-PS-004 | 父子树追读跨过不相关会话的序号后，仍与同一游标的历史查询一致 | 集成：交错提交两棵树事件，从已保存的项目游标重新跟随 | `tests/integration/test_persistence.py` | `test_ac_ps_007` |
| AC-PS-008 | F-PS-005 | 重开项目后，可按已提交的附件引用读取原字节 | 集成：写入固定字节与引用，关闭并重开宿主，从附件读取入口比对 | `tests/integration/test_persistence.py` | `test_ac_ps_008` |
| AC-PS-009 | F-PS-005 | 附件发布失败时，历史中不出现该附件引用 | 集成：在对象发布时注入 I/O 错误，从独立读连接检查引用 | `tests/integration/test_persistence.py` | `test_ac_ps_009` |
| AC-PS-010 | F-PS-005 | 替换已引用附件为不同的同长度字节后，读取报告摘要不匹配 | 集成：破坏测试 home 内对象，调用公开读取入口检查结构化错误 | `tests/integration/test_persistence.py` | `test_ac_ps_010` |
| AC-PS-011 | F-PS-006 | 导出内容与清单水位对应的父子历史及附件集合一致 | 集成：在快照读取期间并发提交新事件，比较导出文件、对象摘要及水位查询 | `tests/integration/test_persistence.py` | `test_ac_ps_011` |
| AC-PS-012 | F-PS-006 | 导出发布前中断，目标目录中没有可见的该次导出 | 集成：在临时文件写完、目录发布前终止进程，检查公开导出目录 | `tests/integration/test_persistence.py` | `test_ac_ps_012` |
| AC-PS-013 | F-PS-007 | 更换插件配置后，重建出的模型输入仍与假模型此前收到的输入一致 | 集成：从历史重放模型请求，比较消息、工具定义、模型选项与附件字节 | `tests/integration/test_persistence.py` | `test_ac_ps_013` |
| AC-PS-014 | F-PS-007 | 重放过程中模型、工具和 Lua 执行入口没有调用 | 集成：安装遇调用即报错的执行捕获器，再通过公开入口重放已提交历史 | `tests/integration/test_persistence.py` | `test_ac_ps_014` |
| AC-PS-015 | F-PS-008 | 对同一中断历史连续恢复两次，第二次不增加任何结算事件 | 集成：终止持有活跃委派的宿主，先后用两个新宿主取得写入权并恢复，对比结算事件集合 | `tests/integration/test_persistence.py` | `test_ac_ps_015` |
| AC-PS-016 | F-PS-009 | 子activation终态插入后、父通知事实提交前中断事务，读者看不到半次完成交付 | 独立进程：在两条持久记录间终止写入，从只读连接检查两者不可部分可见；原启动回执保持原样 | `tests/integration/test_persistence.py` | `test_ac_ps_016` |
| AC-PS-017 | F-PS-009 | 子终态与父通知同时可见且前者event_id更小，旧启动回执未改写 | 集成：按run_id、父会话及创建call_id查询回执／终态／通知，比较项目顺序及原回执摘要 | `tests/integration/test_persistence.py` | `test_ac_ps_017` |
| AC-PS-018 | F-PS-008、F-PS-009 | 子完成到通知投递间崩溃，重复恢复不重跑子模型、不重写回执、不重复通知 | 独立进程：在持久完成与父接纳间中断，连续两次恢复，检查通知唯一键和模型零调用 | `tests/integration/test_persistence.py` | `test_ac_ps_018` |
| AC-PS-019 | F-PS-010 | 执行进程退出后，可查询根派发原文、两子各自调用和结果，并按创建来源关联 | 安装包双进程：首进程执行委派，次进程只读查询；比较原始prompt、call_id、run_id与各子事实，模型及工具捕获器零调用 | `tests/integration/test_persistence.py` | `test_ac_ps_019` |
| AC-PS-020 | F-PS-010 | 原工作区不存在或历史未闭合时，只读查询仍返回已提交原事实，不建库、不修复、不取得写锁 | 独立进程：首写者持锁时查询已提交前缀；另对崩溃项目移开测试工作区，核对查询前后逻辑事件不变、未登记ID不产生项目；不以WAL运行文件变化冒充历史写入 | `tests/integration/test_persistence.py` | `test_ac_ps_020` |
| AC-PS-021 | F-PS-011 | 模型或工具前的flush失败时，对应外部执行器零调用 | 安装包参数化故障注入：先接纳append再让耐久屏障失败，分别用模型传输和worker捕获器核对未派发 | `tests/integration/test_persistence.py` | `test_ac_ps_021` |
| AC-PS-022 | F-PS-011 | COMMIT后、公开帧发送前进程中断，重开可追读该批事实一次，序号及结果不改写 | 独立进程：在数据库提交与帧递送间终止，按持久游标补读，重复查询不新增事件；不要求崩溃前stdout已收到该帧 | `tests/integration/test_persistence.py` | `test_ac_ps_022` |
| AC-PS-023 | F-PS-008 | 显式恢复根A时，只修复A及其已登记子，不修复同项目根B或自动启动模型 | 独立进程：保留两棵未闭合树，恢复A后独立读连接核对B事件逐字不变；二次恢复A无新增结算 | `tests/integration/test_persistence.py` | `test_ac_ps_023` |
| AC-PS-024 | F-PS-012 | 无workspace的嵌入请求使用同home唯一空绑定项目，不取cwd、不开放文件能力；不同home历史隔离 | 安装包嵌入：两个cwd下顺次打开纯模型应用，对比项目ID、workspace_path=null与新进程历史；另一home和真实workspace项目不可串入 | `tests/integration/test_persistence.py` | `test_ac_ps_024` |
| AC-PS-025 | F-PS-005、F-PS-007 | 重开并重建请求时，重复附件仍保留原顺序和原字节，不因对象去重丢引用 | 安装包双进程：用户输入与read_image各包含有序重复图；替换插件配置后按请求记录读取，逐块比对原传输输入和公开摘要零载荷 | `tests/integration/test_persistence.py` | `test_ac_ps_025` |
| AC-PS-026 | F-PS-006 | 导出超过显式配置上限或对象缺失／损坏时明确失败，不产生可见的完整导出目录 | 安装包：分别触发包含附件字节的总量上限及缺失／同长度损坏，核对原历史不变、无半目录，不以跳过对象降级成功 | `tests/integration/test_persistence.py` | `test_ac_ps_026` |
| AC-PS-027 | F-PS-006 | 导出目录已发布但最终同步结果无法确认时，调用方收到结果未知及可能位置，不被报告为未发生 | 宿主发布故障注入：在原子发布后令父目录同步失败，核对结果未知、目标原件可验证且无自动重试创建第二次导出 | `tests/integration/test_persistence.py` | `test_ac_ps_027` |
| AC-PS-028 | F-PS-011 | flush失败前仅在内存接纳的事实，不会作为持久事件出现在公开输出 | 安装包：挂住公开观察，接纳事实后注入提交失败，核对独立只读连接与全部公开帧；preview单独分类，不作为持久事实断言 | `tests/integration/test_persistence.py` | `test_ac_ps_028` |
| AC-PS-030 | F-PS-013 | 项目目录名等于工作区绝对路径换成的横线名；子会话目录在所属根的 `subagents` 下，事件库留在项目目录 | 单元：登记临时工作区并写入根、子 header，核对目录与 `state.sqlite3` 位置 | `tests/unit/test_project_store.py` | `test_ac_ps_030` |
| AC-PS-031 | F-PS-001 | 兄弟项目持有短暂排他锁时，另一工作区仍登记成功且项目 ID 不同 | 单元：登记后用外部连接独占回滚日志库约 0.3 秒，同时打开另一工作区 | `tests/unit/test_project_store.py` | `test_ac_ps_031` |
| AC-PS-032 | F-PS-014 | 会话列表的标题是该会话第一条非空输入，后续输入不覆盖。项目标识和目录名不变 | 单元：写入根与子的输入后查询 `list_sessions` | `tests/unit/test_project_store.py` | `test_ac_ps_032` |
| AC-PS-033 | F-PS-015 | 一个投影键抛错后停在已接受前缀，另一键继续吃完同批 | Lua 5.4：登记两个键，中间事件让第一键失败 | `tests/unit/test_session_projection.py` | `test_ac_ps_033` |

## 执行要求

使用独立进程和只读连接核对实际提交；故障注入仅在测试侧，禁止测试直接补写业务成功记录。AC-PS-016／017按run_id选择activation终态与对应父待消息，不误用更早的子turn终态；AC-PS-013／014读取历史请求时安装执行捕获器，任何Lua、模型或工具调用均失败。原始证据保留提交水位、调用来源和退出码，不能用上游JSONL或本地内存帧替代本地SQLite验收。

## 退役清单

编号只增不减、不复用；原要求由Git追溯，退役不计通过。

| 退役标号 | 退役原因 |
|---|---|
| AC-PS-004–005 | 异步协议重构，启动回执与子完成解耦；完成通知事务由AC-PS-016–017验证 |
| AC-PS-029 | 平级会话目录看不出子会话属于哪条根；由 AC-PS-030 验证嵌在所属根的 subagents 下 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无持久化实现或测试锚点 |
| 2026-11-27 | AC-PS-004–005 | 文档退役，非通过 | 原义保留，异步完成通知使用016–018新编号；不删除失联锚点 |
| 2026-11-27 | AC-PS-016–018 | 文档规划，未执行 | 全部留TASK-011，010不实现数据库或持久唯一通知 |
| 2026-11-30 | AC-PS-001–003、006–028 | 未执行 | 新增019–028尚无测试锚点；既有退役记录保留，未以空测试或跳过计通过 |
| 2026-12-02 | AC-PS-001／002／006／007／019／020 | 阻塞，未执行 | 当前有效节点已存在，源码已有只读历史服务，不重复实现；官方门禁PS匹配26/28，退役004／005仍失联，全量247项38失联。未进入产品执行，见[TUI前核验](../../docs/upstream/tui-readiness.md) |

## 2026-12-03授权简化退役后的安装版验收

用户明确授权两列退役清单、同因合并及Git追溯；官方脚本仅排除清单中的旧编号，不计退役通过。CL／PM／PS／AP／SA现行125/125、0失联、0幽灵、退出0后，重新构建并安装wheel[cli]，再执行全部30个AC共42个参数化节点，42通过、0skip、56.68秒。旧阻塞与诊断记录保留，不追认通过。

解释器`/tmp/dsh-lua-task018-authorized-verify/bin/python`；非可编辑安装，76个Python／Lua文件与wheel及源码一致，无TUI框架。wheel SHA256 `b9c117429a574cfde4ac8f0414305a467971448b8e5289dba84bc475521f2781`。原始命令、前置门禁、JUnit和时序／指纹核验见项目`.claude/task018-authorized-acceptance/`。

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-PS-001 | 安装版通过 | `tests/integration/test_persistence.py::test_ac_ps_001`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-PS-002 | 安装版通过 | `tests/integration/test_persistence.py::test_ac_ps_002`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-PS-006 | 安装版通过 | `tests/integration/test_persistence.py::test_ac_ps_006`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-PS-007 | 安装版通过 | `tests/integration/test_persistence.py::test_ac_ps_007`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-PS-019 | 安装版通过 | `tests/integration/test_persistence.py::test_ac_ps_019`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-PS-020 | 安装版通过 | `tests/integration/test_persistence.py::test_ac_ps_020`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-08 | AC-PS-029 | 退役，非通过 | 平级目录不能表示子会话属于哪条根。见退役清单 |
| 2026-12-08 | AC-PS-030 | 源码单测通过 | `tests/unit/test_project_store.py::test_ac_ps_030` 通过。子目录在所属根的 `subagents` 下，`state.sqlite3` 留在项目目录。未重跑安装包全量 |
| 2026-12-09 | AC-PS-031 | 源码单测通过 | `tests/unit/test_project_store.py::test_ac_ps_031` 通过。兄弟项目排他 0.3 秒时另一工作区仍登记。4117 运行 `d22c7e87a9e64fac9635003256784f74` 在同样窗口内 accepted。未重跑安装包 |
| 2026-12-09 | AC-PS-032 | 源码单测通过 | `pytest tests/unit/test_project_store.py::test_ac_ps_032 -q` 通过。标题是第一条非空 input，后续输入不覆盖，子会话用自己的输入。项目标识与目录名不变。未重跑安装包 |
