# 验收契约：终端界面

> 功能来源：[终端界面](../../docs/features/tui.md)；设计：[D-UI-001](../../docs/designs/D-UI-001-event-driven-tui.md)
> 先运行 `feat-verify check`；通过后，在项目根目录执行 `python -m pytest` 加表中 `文件::测试名`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-001 | F-UI-001 | 重开宿主并选择会话后，终端视图含上一次提交的助手文本 | 集成：写入一次对话，关闭重开，读取终端视图 | `tests/integration/test_tui.py` | `test_ac_ui_001` |
| AC-UI-002 | F-UI-002 | 挂起最终提交时，终端视图已显示首段预览 | 集成：假模型发送首段后卡在屏障，读取终端视图 | `tests/integration/test_tui.py` | `test_ac_ui_002` |
| AC-UI-003 | F-UI-003 | 同时暂停根工具与子代理时，界面为两者呈现分别可识别的运行状态 | 集成：用事件屏障保持工作进行，按稳定标识检查终端视图 | `tests/integration/test_tui.py` | `test_ac_ui_003` |
| AC-UI-004 | F-UI-004 | 用户取消指定轮次后，其界面显示已取消 | 集成：挂起活跃轮次，通过终端入口触发取消，等待持久终态 | `tests/integration/test_tui.py` | `test_ac_ui_004` |
| AC-UI-005 | F-UI-005 | 终端提交拒绝后，宿主记录同一审批请求的拒绝决定 | 集成：注入审批请求，操作终端入口，按请求标识查询决定 | `tests/integration/test_tui.py` | `test_ac_ui_005` |
| AC-UI-006 | F-UI-006 | 从独立 TUI 入口提交的提示词产生可见的助手回复 | 集成：启动 `dsh-lua-tui`，模拟终端输入并观察屏幕；令 CLI 启动入口一旦被调用就失败 | `tests/integration/test_tui.py` | `test_ac_ui_006` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无终端界面或测试实现 |
