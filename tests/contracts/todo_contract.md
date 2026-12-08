# 验收契约：单会话待办

> 功能来源：[待办](../../docs/features/todo.md)；设计：[D-TD-001](../../docs/designs/D-TD-001-session-todo.md)
> 测试名含 `ac_td_00x`。在仓库根执行 `LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_todo.lua`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-TD-001 | F-TD-001 | 见 F-TD-001。经 `todo_write` 整表替换，当前清单只剩新表且条目无身份字段 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_001` |
| AC-TD-002 | F-TD-002 | 见 F-TD-002。成功回执分别给出三种状态条数，计数不入事件 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_002` |
| AC-TD-003 | F-TD-003 | 见 F-TD-003。空内容、重复、多余字段、非法状态整次拒绝且不写事件 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_003` |
| AC-TD-004 | F-TD-004 | 见 F-TD-004。`plugins.todo` 的 `setup(ctx, config)` 缺布尔或非布尔则加载失败 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_004` |
| AC-TD-005 | F-TD-005 | 见 F-TD-005。并行开关为真时多条进行中同时留在当前清单 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_005` |
| AC-TD-006 | F-TD-006 | 见 F-TD-006。并行开关为假时第二条进行中拒绝整表且不写事件 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_006` |
| AC-TD-007 | F-TD-007 | 见 F-TD-007。同会话多次成功写入后，读到的是最后一条 `todo/write` | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_007` |
| AC-TD-008 | F-TD-008 | 见 F-TD-008。新实例只回放关闭前的日志，得到最后一条成功快照 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_008` |
| AC-TD-009 | F-TD-009 | 见 F-TD-009。子会话写入不改变父会话当前清单 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_009` |
| AC-TD-010 | F-TD-010 | 见 F-TD-010。父会话写入不改变子会话当前清单 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_010` |
| AC-TD-011 | F-TD-011 | 见 F-TD-011。没有 Agent 会话的 `todo_write` 被拒绝且不写事件 | 单元 | `tests/unit/test_todo.lua` | `test_ac_td_011` |

## 退役清单

编号只增不减、不复用；同因可合并范围，原要求由 Git 追溯，退役不计通过。

| 退役标号 | 退役原因 |
|---|---|

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-TD-001–011 | 通过 | `LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_todo.lua` 退出码 0，输出「待办单测通过」 |
