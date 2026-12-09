# 验收契约：同会话目标

> 功能来源：[目标](../../docs/features/goal.md)；设计：[D-GL-001](../../docs/designs/D-GL-001-same-session-goal.md)、[D-GL-002](../../docs/designs/D-GL-002-goal-team-gate.md)
> 先运行 `feat-verify check`。Lua 5.4 运行 `tests/unit/test_goal.lua`，测试名即锚点。缺失或跳过不算通过。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-GL-001 | F-GL-001 | 未完成目标再次 create 被拒绝，投影仍是原目标 | Lua 5.4：active、paused、blocked 各拒绝一次并核对标识与事件数 | `tests/unit/test_goal.lua` | `test_ac_gl_001` |
| AC-GL-002 | F-GL-002 | 完成后 create 替换为新的当前目标 | Lua 5.4：complete 后再 create，核对新标识且旧目标不再是投影 | `tests/unit/test_goal.lua` | `test_ac_gl_002` |
| AC-GL-003 | F-GL-003 | 省略上限时快照与投影均为 256 | Lua 5.4：不传 max_goal_rounds，读投影和 goal/change | `tests/unit/test_goal.lua` | `test_ac_gl_003` |
| AC-GL-004 | F-GL-004 | 非正整数上限拒绝且日志仍空 | Lua 5.4：0、负数、小数、字符串、布尔各拒绝一次 | `tests/unit/test_goal.lua` | `test_ac_gl_004` |
| AC-GL-005 | F-GL-005 | get_goal 返回内容、阶段、id、revision，且副本不可回写 | Lua 5.4：调用 get_goal 后改返回表再读 | `tests/unit/test_goal.lua` | `test_ac_gl_005` |
| AC-GL-006 | F-GL-006 | edit 只替换内容或上限，阶段保持 | Lua 5.4：分两次 edit，核对阶段与未改字段 | `tests/unit/test_goal.lua` | `test_ac_gl_006` |
| AC-GL-007 | F-GL-007 | pause 后目标仍在且空闲不再排队 | Lua 5.4：pause 后调用驱动器空闲入口，核对队列为空 | `tests/unit/test_goal.lua` | `test_ac_gl_007` |
| AC-GL-008 | F-GL-008 | 有余量的 blocked 经 resume 回到 active、armed，原因消失 | Lua 5.4：人 blocked 后再 resume | `tests/unit/test_goal.lua` | `test_ac_gl_008` |
| AC-GL-009 | F-GL-009 | active 且 disarmed 的 resume 只补武装并清原因 | Lua 5.4：agent/created 后 resume | `tests/unit/test_goal.lua` | `test_ac_gl_009` |
| AC-GL-010 | F-GL-010 | 轮次耗尽的 stopped 目标拒绝 resume，原因与修订不动 | Lua 5.4：上限 1 并进入一轮后 blocked，再 resume | `tests/unit/test_goal.lua` | `test_ac_gl_010` |
| AC-GL-011 | F-GL-011 | 人与匹配的 Goal Round 都能 complete，之后不再排队 | Lua 5.4：两条路径分别 complete，再触发空闲 | `tests/unit/test_goal.lua` | `test_ac_gl_011` |
| AC-GL-012 | F-GL-012 | 空说明、弱说明、未达默认 3 轮的 Goal Round blocked 拒绝；非正整数下限无法部署 | Lua 5.4：核对修订不变，并在第 3 轮放行 | `tests/unit/test_goal.lua` | `test_ac_gl_012` |
| AC-GL-013 | F-GL-013 | 人在 0 轮 blocked 写入稳定代码与说明，续跑停止 | Lua 5.4：核对 model-reported 与空闲队列 | `tests/unit/test_goal.lua` | `test_ac_gl_013` |
| AC-GL-014 | F-GL-014 | 非直接人类且非匹配 Goal Round 时 complete 与 blocked 拒绝 | Lua 5.4：模型轮、子会话、错误修订各试两种动作 | `tests/unit/test_goal.lua` | `test_ac_gl_014` |
| AC-GL-015 | F-GL-015 | 子会话 create 拒绝，父投影与子日志不变 | Lua 5.4：父目标已存在时由 child 调用 create_goal | `tests/unit/test_goal.lua` | `test_ac_gl_015` |
| AC-GL-016 | F-GL-016 | 子会话 edit、pause、resume 拒绝，父投影不变 | Lua 5.4：三种动作各拒绝一次 | `tests/unit/test_goal.lua` | `test_ac_gl_016` |
| AC-GL-017 | F-GL-017 | 根会话非直接人类消息不能 create、edit、pause、resume | Lua 5.4：模型来源轮覆盖四个动作 | `tests/unit/test_goal.lua` | `test_ac_gl_017` |
| AC-GL-018 | F-GL-018 | clear 后投影为空，日志保留原事件和墓碑修订 | Lua 5.4：人调用 clear，再 get_goal | `tests/unit/test_goal.lua` | `test_ac_gl_018` |
| AC-GL-019 | F-GL-019 | update_goal 枚举没有 clear，调用 clear 不清投影 | Lua 5.4：读 schema 并提交 action=clear | `tests/unit/test_goal.lua` | `test_ac_gl_019` |
| AC-GL-020 | F-GL-020 | 六种获准变更各追加一条 goal/change 全量快照 | Lua 5.4：按序核对 operation、阶段、内容与无激活字段 | `tests/unit/test_goal.lua` | `test_ac_gl_020` |
| AC-GL-021 | F-GL-021 | 过期 id 或 revision 拒绝且不追加事件 | Lua 5.4：edit、pause、clear 各用过期引用 | `tests/unit/test_goal.lua` | `test_ac_gl_021` |
| AC-GL-022 | F-GL-022 | 四种生命周期边缘后阶段仍为 active、激活为 disarmed，日志无武装记录 | Lua 5.4：agent/created、restore、fork、新进程 | `tests/unit/test_goal.lua` | `test_ac_gl_022` |
| AC-GL-023 | F-GL-023 | 上述边缘在 resume 前不排队，resume 后才向原会话排一轮 | Lua 5.4：每条边缘触发空闲，最后 resume 再空闲 | `tests/unit/test_goal.lua` | `test_ac_gl_023` |
| AC-GL-024 | F-GL-024 | 只挂服务不武装已有目标也不排队；后挂驱动器保持本进程 create 的 armed，空闲且条件齐备时向原会话排队 | Lua 5.4：重挂服务；先 create 再挂驱动器 | `tests/unit/test_goal.lua` | `test_ac_gl_024` |
| AC-GL-025 | F-GL-025 | 条件齐备且后代已停时只向原会话排队，不新开 Agent、不派子代理 | Lua 5.4：运行中不排，空闲且 is_settled 后排一轮 | `tests/unit/test_goal.lua` | `test_ac_gl_025` |
| AC-GL-026 | F-GL-026 | 子代理未停稳时不排队，停稳后才排 | Lua 5.4：is_settled 从假变真 | `tests/unit/test_goal.lua` | `test_ac_gl_026` |
| AC-GL-027 | F-GL-027 | 人类消息和被拒绝预留不增加 rounds_started，进入步骤才增加 | Lua 5.4：三种输入后数 goal/round | `tests/unit/test_goal.lua` | `test_ac_gl_027` |
| AC-GL-028 | F-GL-028 | 上限用尽写入 round-limit 并不再排队 | Lua 5.4：上限 2，两次进入后空闲 | `tests/unit/test_goal.lua` | `test_ac_gl_028` |
| AC-GL-029 | F-GL-029 | 目标轮取消在下次空闲暂停且不重开；无关取消只解除武装 | Lua 5.4：两个会话分别取消 | `tests/unit/test_goal.lua` | `test_ac_gl_029` |
| AC-GL-030 | F-GL-030 | 卸驱动器、关进程、卸目标服务都只解除武装，阶段可保持 active | Lua 5.4：三次解除前后核对阶段与事件数 | `tests/unit/test_goal.lua` | `test_ac_gl_030` |
| AC-GL-031 | F-GL-031 | 未完成团队任务使 complete 失败，目标与任务都不变；任务完成后 complete 成功 | Lua 5.4：同一日志里的任务板与 update_goal | `tests/unit/test_goal.lua` | `test_ac_gl_031` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-GL-001–030 | 通过 | Lua 5.4 退出 0：`LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_goal.lua`，输出「目标单测通过」 |
| 2026-12-09 | AC-GL-031 | 通过 | 同上命令退出 0。未完成任务拒绝 complete，修订与任务状态不变；任务完成后 complete 成功 |
