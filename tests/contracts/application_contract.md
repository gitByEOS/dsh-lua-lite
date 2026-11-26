# 验收契约：可嵌入应用接口

> 功能来源：[应用接口](../../docs/features/application.md)；设计：[D-AP-001](../../docs/designs/D-AP-001-embeddable-application.md)
> 先运行 `feat-verify check`；通过后，在项目根目录执行 `python -m pytest` 加表中 `文件::测试名`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-AP-001 | F-AP-001 | 不安装 TUI 的 Python 进程可以通过包根装配 Lua 并结算一轮 | 打包集成：安装含 Lua 运行时的构建包，以 Lua 假模型提供方验证后端入口 | `tests/integration/test_application.py` | `test_ac_ap_001` |
| AC-AP-002 | F-AP-002 | 两个并行运行的实例各自将请求交给本组合的模型插件 | 集成：为两个临时项目分别覆盖模型条目，按请求捕获器断言路由 | `tests/integration/test_application.py` | `test_ac_ap_002` |
| AC-AP-003 | F-AP-002 | 同名工具在不同实例返回各自注册的结果 | 集成：分别装配两个同名但返回不同值的 Lua 工具插件，比较假模型收到的结果 | `tests/integration/test_application.py` | `test_ac_ap_003` |
| AC-AP-004 | F-AP-003 | 从未打开帧迭代器也能等待成功结算 | 集成：只调用句柄的 `result()`，以有界等待断言终态 | `tests/integration/test_application.py` | `test_ac_ap_004` |
| AC-AP-005 | F-AP-003 | 首段预览后关闭迭代器，不会取消该轮 | 集成：关闭观察后释放假模型屏障，等待成功终态 | `tests/integration/test_application.py` | `test_ac_ap_005` |
| AC-AP-006 | F-AP-004 | 活跃轮次未释放时，再次向同一会话提交返回忙碌 | 集成：保持首轮模型请求挂起，经公开接口提交第二次 | `tests/integration/test_application.py` | `test_ac_ap_006` |
| AC-AP-007 | F-AP-005 | 应用进入关闭阶段后拒绝新输入 | 集成：挂起一个收尾步骤，再通过公开入口提交新轮次 | `tests/integration/test_application.py` | `test_ac_ap_007` |
| AC-AP-008 | F-AP-005 | 关闭返回前，进行中的轮次已持久化取消结算 | 集成：保持假模型活跃，关闭应用，从独立只读入口检查原轮次 | `tests/integration/test_application.py` | `test_ac_ap_008` |
| AC-AP-009 | F-AP-006 | 更换观察者后，未答复请求仍可按原请求 ID 查询 | 集成：挂起审批，关闭旧观察，调用应用查询接口 | `tests/integration/test_application.py` | `test_ac_ap_009` |
| AC-AP-010 | F-AP-007 | 首轮结束及下一轮开始后，迟读的首轮公开事件序列与首轮父子历史一致 | 集成：先让带子代理的轮次结算并另开一轮，再消费原句柄，与同一水位的历史投影比对 | `tests/integration/test_application.py` | `test_ac_ap_010` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无应用实现及测试锚点 |
| 2026-11-27 | AC-AP-001、AC-AP-004–007、AC-AP-009 | 切片通过 | 安装环境 `pytest` 6 项通过：嵌入一轮、独立 `result()`、关闭观察不取消、同会话忙碌、关闭后拒新轮、按 ID 查询待审。AC-AP-002／003／008／010 仍无测试名实现 |
