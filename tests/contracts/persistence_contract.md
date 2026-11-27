# 验收契约：持久化

> 功能来源：[持久化](../../docs/features/persistence.md)；设计：[D-PS-001](../../docs/designs/D-PS-001-project-storage.md)
> 先运行 `feat-verify check`；通过后，在项目根目录执行 `python -m pytest` 加表中 `文件::测试名`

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

## 退役验收：原文与编号保留

| AC 编号 | 原关联功能 | 原验收项目 | 原验收手段 | 原验收脚本 | 原测试名 | 退役原因与替代 |
|---|---|---|---|---|---|---|
| AC-PS-004 | F-PS-003 | 子终态插入后、父结果提交前中断事务，读者看不到孤立的子终态 | 集成：在两次插入之间终止写入进程，从只读连接查询，不触发修复 | `tests/integration/test_persistence.py` | `test_ac_ps_004` | 原父工具结果现为启动回执，不等子终态；由AC-PS-016替代，旧锚点不复用 |
| AC-PS-005 | F-PS-003 | 成功结算时，子终态的项目事件序号小于父结果 | 集成：对已正常提交的委派按父调用键查询两条事件并比较序号 | `tests/integration/test_persistence.py` | `test_ac_ps_005` | 改验证子终态与父完成通知顺序，由AC-PS-017替代，旧锚点不复用 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无持久化实现或测试锚点 |
| 2026-11-27 | AC-PS-004–005 | 文档退役，非通过 | 原义保留，异步完成通知使用016–018新编号；不删除失联锚点 |
| 2026-11-27 | AC-PS-016–018 | 文档规划，未执行 | 全部留TASK-011，010不实现数据库或持久唯一通知 |
