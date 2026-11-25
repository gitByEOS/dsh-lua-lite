# 验收契约：子代理

> 功能来源：[子代理](../../docs/features/subagents.md)；设计：[D-SA-001](../../docs/designs/D-SA-001-local-delegation.md)
> 先运行 `feat-verify check`；通过后，在项目根目录执行 `python -m pytest` 加表中 `文件::测试名`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-SA-001 | F-SA-001 | 父会话可按原委派调用 ID 查到保存该任务的子会话 | 集成：假模型发出委派，按父调用 ID 查询子会话，检查保存的任务 | `tests/integration/test_subagents.py` | `test_ac_sa_001` |
| AC-SA-002 | F-SA-001 | 父模型收到子代理已提交的答案，结果对应原委派调用 ID | 集成：假子模型返回固定值，检查父模型下一次请求中的工具结果 | `tests/integration/test_subagents.py` | `test_ac_sa_002` |
| AC-SA-003 | F-SA-002 | 根工具和委派在同一批中启动，子代理调用同一 Lua 插件后整批完成 | 集成：模型与能力许可各一个、Lua worker 两个；用根工具的 Lua 阶段屏障保持根调用进行但不持能力许可，观察子工具结算后才释放根工具 | `tests/integration/test_subagents.py` | `test_ac_sa_003` |
| AC-SA-004 | F-SA-003 | 根轮次的取消终态在已启动子轮次的取消终态之后提交 | 集成：挂起假子模型，取消根轮次并保留子轮次收尾屏障，验证根轮次在释放屏障前无终态，再按提交观察顺序断言 | `tests/integration/test_subagents.py` | `test_ac_sa_004` |
| AC-SA-005 | F-SA-004 | 超出根轮次累计委派预算的调用被拒绝且没有关联子会话 | 集成：预算设为一并提交第二次委派，按第二次调用 ID 查询拒绝结果和子会话关系 | `tests/integration/test_subagents.py` | `test_ac_sa_005` |
| AC-SA-006 | F-SA-004 | 子代理发出的委派被拒绝并且未创建孙会话 | 集成：假子模型提交委派，检查其工具结算及会话关系 | `tests/integration/test_subagents.py` | `test_ac_sa_006` |
| AC-SA-007 | F-SA-005 | 子代理的越权能力请求未进入执行器 | 集成：父会话可读工作区文本但不授予子代理该能力；假子模型触发真实 Lua 工具，在宿主能力执行器验证无调用 | `tests/integration/test_subagents.py` | `test_ac_sa_007` |
| AC-SA-008 | F-SA-006 | 恢复后，未结算的委派调用获得中断终态 | 集成：从含已登记未结算委派的独立持久库恢复，按原调用 ID 检查中断结算 | `tests/integration/test_subagents.py` | `test_ac_sa_008` |
| AC-SA-009 | F-SA-006 | 恢复不会重新调用子模型 | 集成：恢复中断委派后，以子模型调用捕获器确认未重新发送请求 | `tests/integration/test_subagents.py` | `test_ac_sa_009` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无子代理或测试实现 |
