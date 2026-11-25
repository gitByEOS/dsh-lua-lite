# 验收契约：并行工具

> 功能来源：[并行工具](../../docs/features/tools.md)；设计：[D-TL-001](../../docs/designs/D-TL-001-parallel-tools.md)
> 先运行 `feat-verify check`；通过后，在项目根目录执行 `python -m pytest` 加表中 `文件::测试名`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-TL-001 | F-TL-001 | 调用甲尚未结算时，已观察到同插件调用乙进入能力执行器 | 集成：用两个真实 Lua worker；在执行器中挂起甲，等待乙到达屏障；超时只判失败，不以时长推断并行 | `tests/integration/test_tools.py` | `test_ac_tl_001` |
| AC-TL-002 | F-TL-002 | 强制乙先结算后，下一次模型请求仍按甲、乙排列工具结果 | 集成：用可控屏障强制完成顺序，检查假模型收到的工具调用 ID 顺序 | `tests/integration/test_tools.py` | `test_ac_tl_002` |
| AC-TL-003 | F-TL-003 | 释放被占 worker 后，已取消的排队调用没有启动 | 集成：占满 worker 并等待排队确认，取消所属轮次，释放 worker 后检查执行入口记录 | `tests/integration/test_tools.py` | `test_ac_tl_003` |
| AC-TL-004 | F-TL-004 | 取消结算后送达迟到结果，调用在持久日志仍只有一个终态 | 集成：挂起活跃调用，触发取消，再从测试 worker 传送迟到结果，按调用 ID 计数 | `tests/integration/test_tools.py` | `test_ac_tl_004` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无工具调度或测试实现 |
