# 验收契约：团队任务板

> 功能来源：[团队任务板](../../docs/features/team.md)；设计：[D-TM-001](../../docs/designs/D-TM-001-team-task-dag.md)、[D-TM-002](../../docs/designs/D-TM-002-stable-policy-prefix.md)、[D-TM-003](../../docs/designs/D-TM-003-disable-team-mode.md)
> 测试名含 `ac_tm_00x`。在仓库根执行 `LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_team.lua`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-TM-002 | F-TM-002 | 见 F-TM-002。根保存开启后，后代准备步骤露出四个工具和同一份策略 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_002` |
| AC-TM-003 | F-TM-003 | 见 F-TM-003。关闭后再准备不露出工具，子代理仍在树上 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_003` |
| AC-TM-004 | F-TM-004 | 见 F-TM-004。工具收起后仍能从根日志读回已写任务 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_004` |
| AC-TM-005 | F-TM-005 | 见 F-TM-005。历史名册只被解码，不能成为分配目标，历史邮件不进收件箱 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_005` |
| AC-TM-006 | F-TM-006 | 见 F-TM-006。成员创建得到根上的无主 pending 完整快照，id 为未用过的 task-n，修订为 1 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_006` |
| AC-TM-007 | F-TM-007 | 见 F-TM-007。默认 256 满额后创建失败且不追加；删除不占额度、不进列表、仍留在日志 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_007` |
| AC-TM-008 | F-TM-008 | 见 F-TM-008。缺边、重复、自指和成环都整次拒绝；成环为 TEAM_TASK_DEPENDENCY_CYCLE | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_008` |
| AC-TM-009 | F-TM-009 | 见 F-TM-009。ready 只在读取和成功回执出现，不写回日志，列表和读取不追加事件 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_009` |
| AC-TM-010 | F-TM-010 | 见 F-TM-010。未就绪 claim 得到 TEAM_TASK_BLOCKED，修订不变 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_010` |
| AC-TM-011 | F-TM-011 | 见 F-TM-011。未就绪时指给某人被拒绝；卸负责人仍回到无主 pending 并增加修订 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_011` |
| AC-TM-012 | F-TM-012 | 见 F-TM-012。复查任务在编码未完成时不能认领，复查代理仍可先结束 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_012` |
| AC-TM-013 | F-TM-013 | 见 F-TM-013。他人已拥有时 claim 得到 TEAM_TASK_ALREADY_CLAIMED，修订不变 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_013` |
| AC-TM-014 | F-TM-014 | 见 F-TM-014。同一修订的两个 claim 只有一个成为所有者 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_014` |
| AC-TM-015 | F-TM-015 | 见 F-TM-015。无主或已属于自己的就绪 claim 记下当时会话与名字，修订加 1 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_015` |
| AC-TM-038 | F-TM-015 | `claim` 带调用者自己的名字成功并记下本人；带别人的名字得到 `TEAM_INVALID_ARGUMENT`，修订不变 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_038` |
| AC-TM-016 | F-TM-016 | 见 F-TM-016。越权、过期修订、已删除三种拒绝都不追加事件 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_016` |
| AC-TM-017 | F-TM-017 | 见 F-TM-017。所有者或 Lead 释放进行中任务后回到无主 pending | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_017` |
| AC-TM-018 | F-TM-018 | 见 F-TM-018。编辑至少改动标题、说明、写入范围之一时追加完整快照 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_018` |
| AC-TM-019 | F-TM-019 | 见 F-TM-019。整表替换 blockedBy 通过校验后旧边消失，修订加 1 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_019` |
| AC-TM-020 | F-TM-020 | 见 F-TM-020。完成后下游不被认领、不收消息、不被启动，就绪留到下次读取 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_020` |
| AC-TM-021 | F-TM-021 | 见 F-TM-021。任务变更不结束等待，收件箱不出现隐式消息，空闲代理不被拉起 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_021` |
| AC-TM-022 | F-TM-022 | 见 F-TM-022。重开已完成任务后回到无主 pending 并追加完整快照 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_022` |
| AC-TM-023 | F-TM-023 | 见 F-TM-023。非 Lead 的 reassign 被拒绝且修订不变；成功指派后为 in_progress | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_023` |
| AC-TM-024 | F-TM-024 | 见 F-TM-024。仍有下游时删除得到 TEAM_TASK_HAS_DEPENDENTS；否则离开列表并释放额度 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_024` |
| AC-TM-025 | F-TM-025 | 见 F-TM-025。写入范围重叠只在 pending 或 in_progress 视图警告，不阻止 claim | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_025` |
| AC-TM-026 | F-TM-026 | 见 F-TM-026。列表按创建顺序过滤，默认 50 条、最多 100 条，无名所有者显示会话 id | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_026` |
| AC-TM-027 | F-TM-027 | 见 F-TM-027。get 与创建、更新的成功回执都是最新视图 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_027` |
| AC-TM-028 | F-TM-028 | 见 F-TM-028。team:policy 在任务变化前后是同一段固定文本，不含任务图 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_028` |
| AC-TM-029 | F-TM-029 | 见 F-TM-029。running 只表示有轮次；中断后任务归属和已接纳消息仍在 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_029` |
| AC-TM-030 | F-TM-030 | 见 F-TM-030。刷盘失败或无人确认得到 TEAM_TASK_PERSISTENCE_UNCONFIRMED，取消不撤回已追加记录 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_030` |
| AC-TM-031 | F-TM-031 | 见 F-TM-031。子代理启动回执保持 activation，收工不把任务改成 completed | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_031` |
| AC-TM-032 | F-TM-032 | 见 F-TM-032。作业列表仍是 job_id，任务板不停止这些作业 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_032` |
| AC-TM-033 | F-TM-033 | 见 F-TM-033。伪造根或 Lead 无效，调用按活着的成员判定，无身份不能改任务 | 单元 | `tests/unit/test_team.lua` | `test_ac_tm_033` |

| AC-TM-034 | F-TM-034 | 无配置根默认初始化开启一次，后代继承，真实CLI不带config含四工具与policy | Lua单元＋非编辑安装CLI | `tests/unit/test_team.lua`、`tests/integration/test_cli_planning_tools.py` | `test_ac_tm_034` |
| AC-TM-035 | F-TM-035 | 显式false不提供工具；已有true／false在相反默认下均不覆盖 | Lua单元＋安装CLI | `tests/unit/test_team.lua`、`tests/integration/test_cli_planning_tools.py` | `test_ac_tm_035` |
| AC-TM-036 | F-TM-036 | 无模式旧根初始化一次，历史只读查询前后无新增事实 | Lua单元＋安装CLI | `tests/unit/test_team.lua`、`tests/integration/test_cli_planning_tools.py` | `test_ac_tm_036` |
| AC-TM-037 | F-TM-037 | 连续两次请求以同一说明开头，后一次以前一次为前缀，说明不在末尾；空说明不插入、不改原数组 | Lua单元 | `tests/unit/test_team.lua` | `test_ac_tm_037` |
| AC-TM-039 | F-TM-038 | `forceDisabled` 时无模式根不露团队工具；已存 true 的根准备后写成关闭且工具收起 | Lua单元 | `tests/unit/test_team.lua` | `test_ac_tm_039` |

## 退役清单

编号只增不减、不复用；同因可合并范围，原要求由 Git 追溯，退役不计通过。

| 退役标号 | 退役原因 |
|---|---|
| AC-TM-001 | 用户改默认开启；旧默认关闭验收由034–036替代，不复用编号 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-TM-001–033 | 通过 | `LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_team.lua` 退出码 0，输出「团队任务板内部测试通过」 |
| 2026-12-04 | AC-TM-002–036，001退役不计 | 通过 | Team Lua完整回归及全部15个Lua文件退出0；非编辑最终wheel上新034／035／036与CLI／AP／SA／TL／PM／TUI／ED共163项通过、0skip、212.76秒；默认无配置提供四工具，显式false关闭，历史选择保留，无模式旧根执行初始化一次，只读历史零新增 |
| 2026-12-08 | AC-TM-037 | 通过 | `LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_team.lua` 退出码 0，输出「团队任务板内部测试通过」。连续两次放置后第二次以前一次为前缀，空说明返回原数组 |
| 2026-12-15 | AC-TM-038 | 通过 | 同上命令退出码 0。`claim` 带 `coder`/`lead` 成功，带 `reviewer` 得到 `TEAM_INVALID_ARGUMENT` 且修订仍为 1 |
| 2026-12-23 | AC-TM-039 | 通过 | `LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_team.lua` 退出码 0。`forceDisabled` 时无模式根不露工具；已存 true 写成关闭且不再追加 |

## 本轮安装证据

最终wheel `/tmp/dsh-lua-team-default-final-wheel/dsh_lua-0.1.0-py3-none-any.whl`，SHA256 `f7fb31eea38b423d32a26342c049b1d78f9a1469f5bc94c31be0b6becde6319a`；解释器`/tmp/dsh-lua-team-default-final-verify/bin/python`，无editable，83个Python／Lua文件与源码及包一致。内部290项及172子测试通过、61.77秒。官方受影响模块门禁先通过，原始日志／JUnit／manifest／截图在项目`.claude/team-default-acceptance/`。

旧安装包034／036两项红测失败、Lua默认红测、初轮TUI默认关闭夹具失配及扩展回归19项失败全部保留；后者主要是developer提示改变了“最后一条消息”的旧假设。测试改为定位真实user／tool角色，保留正文、结果和来源断言；权限子进程完整快照增大，读取上限显式8MiB。子代理纯协议Lua夹具显式关闭Team，不隐式依赖旧缺省。

本轮未重装用户`.venv`或干预活进程，不声明旧运行环境已经生效；无外部真实模型、无提交推送。并行会话的子代理名称修正保留在最终包，不归为本轮Team实现。
