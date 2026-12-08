# 验收契约：运行时

> 功能来源：[运行时](../../docs/features/runtime.md)；设计：[D-RT-001](../../docs/designs/D-RT-001-host-and-lua.md)
> 先运行 `feat-verify check`；通过后，在仓库根目录按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后执行`python -m pytest --import-mode=importlib` 加表中 `文件::测试名`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-RT-001 | F-RT-001 | 假模型发出 `preview_text` 请求后，下一次模型请求带有预期 Lua 工具值 | 集成：真实 Lua worker、临时工作区、断言假模型收到的结果 | `tests/integration/test_runtime.py` | `test_ac_rt_001` |
| AC-RT-002 | F-RT-002 | 读取指向工作区外的链接时，观察到 `denied` 结果 | 集成：在真实文件系统建链接，检查对应持久工具结算 | `tests/integration/test_runtime.py` | `test_ac_rt_002` |
| AC-RT-003 | F-RT-003 | 关闭并重开宿主后，已提交轮次的投影与关闭前一致 | 集成：重开独立 SQLite 数据目录，比较轮次投影 | `tests/integration/test_runtime.py` | `test_ac_rt_003` |
| AC-RT-004 | F-RT-004 | 给审批请求回传拒绝后，本次工具以 `denied` 结算 | 集成：注入需审批的能力请求，通过审批接口投递拒绝，断言工具结果 | `tests/integration/test_runtime.py` | `test_ac_rt_004` |
| AC-RT-005 | F-RT-002 | 拒绝路径的文件内容未进入模型请求 | 集成：在工作区外放可识别的标记，断言下一次模型请求不含标记 | `tests/integration/test_runtime.py` | `test_ac_rt_005` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无运行时或测试实现 |
