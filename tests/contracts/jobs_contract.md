# 验收契约：后台任务与持久Shell

> 功能描述来源：[后台任务](../../docs/features/jobs.md)
> 设计方案来源：[D-JB-001](../../docs/designs/D-JB-001-in-process-jobs.md)、[D-JB-002](../../docs/designs/D-JB-002-persistent-shell.md)、[D-JB-003](../../docs/designs/D-JB-003-jobs-and-shell-batch.md)
> 测试名中的单一AC编号为主锚点；独立结果拆分后保留原编号，新增编号只承接原条款拆出的结果，不改变原要求。

## 执行方式与门禁

先在仓库根执行`bash "$HOME/.claude/skills/feat-verify/scripts/feat_check.sh" . JB`。官方脚本给出模块时只核对该模块的失联与幽灵，本模块失联即停。不带模块的全仓扫描仍会因历史失联退出1；那些失联不在本契约，不得删AC消除，也不得用自写过滤代替官方模块参数。门禁通过后才能用已安装非可编辑wheel执行下表精确节点，按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后使用`python -m pytest --import-mode=importlib`；Lua使用5.4。测试缺失、skip、环境或平台阻塞均不算通过。Python节点按上述uv命令追加`文件::测试名`定位；唯一Lua节点使用`LUA_PATH='./lua/?.lua;./lua/?/init.lua;;' lua5.4 tests/unit/test_jobs.lua test_ac_jb_035`，不以整文件运行替代该单项记录。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目（可观测结果） | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-JB-001 | F-JB-001 | 生产方尚未结束时调用方已获得可查的登记回执 | 安装包；执行入口屏障及独立历史读者核对同一标识 | `tests/integration/test_jobs.py` | `test_ac_jb_001` |
| AC-JB-002 | F-JB-001 | 构造失败后无任务执行且原名额可再次使用 | 安装包；构造抛错／让出参数化后再次准入 | `tests/integration/test_jobs.py` | `test_ac_jb_002` |
| AC-JB-003 | F-JB-001 | 并发登记不超过单会话名额上限 | 安装包；九项在途加双启动，持久屏障检查回执及执行计数 | `tests/integration/test_jobs.py` | `test_ac_jb_003` |
| AC-JB-004 | F-JB-001 | 注册提交失败或未知后不执行生产方 | 安装包；提交前／后故障注入与独立读者核对 | `tests/integration/test_jobs.py` | `test_ac_jb_004` |
| AC-JB-005 | F-JB-002 | 非所属会话无法取得或改变同id任务 | 安装包；读／等／观察／停前后比对状态及游标 | `tests/integration/test_jobs.py` | `test_ac_jb_005` |
| AC-JB-006 | F-JB-002 | 运行输出超过容量时仍返回有效UTF-8及明确丢失偏移 | 安装包；多通道中文／四字节字符跨容量读取 | `tests/integration/test_jobs.py` | `test_ac_jb_006` |
| AC-JB-007 | F-JB-002 | 等待超时返回时任务仍在运行 | 安装包；挂住生产方，限时读取后观察状态 | `tests/integration/test_jobs.py` | `test_ac_jb_007` |
| AC-JB-008 | F-JB-003 | 完成、失败或取消竞争后只有一次结算及对应通知 | 安装包；即时结果及重复停止前后按任务标识计数 | `tests/integration/test_jobs.py` | `test_ac_jb_008` |
| AC-JB-009 | F-JB-003 | 所属会话在忙闲及子驻留结束后均能接纳完成通知 | 安装包；忙根／闲根／可继续子参数化，核对认领及执行身份 | `tests/integration/test_jobs.py` | `test_ac_jb_009` |
| AC-JB-010 | F-JB-002 | 未主动读取的输出及私有日志不出现在会话或压缩输入 | 安装包；唯一标记与真实压缩辅助请求比对 | `tests/integration/test_jobs.py` | `test_ac_jb_010` |
| AC-JB-011 | F-JB-004 | 单Agent中断后后台工作仍存活 | 安装包；生产方屏障与轮次中断后观察 | `tests/integration/test_jobs.py` | `test_ac_jb_011` |
| AC-JB-012 | F-JB-004 | 不合作生产方关闭不能报告资源成功释放 | 安装包；取消抛错／不响应取消后检查有界失败 | `tests/integration/test_jobs.py` | `test_ac_jb_012` |
| AC-JB-013 | F-JB-005 | 真新进程恢复不重新执行或补造旧任务结算 | 独立进程；SIGKILL后两次读取已提交事实与执行计数 | `tests/integration/test_jobs.py` | `test_ac_jb_013` |
| AC-JB-014 | F-JB-006 | 前台命令保留真实Shell目录、export与局部状态；旧前后台同PID部分被D-JB-004替代 | 安装包；两次前台检查PID、目录与变量；后台继承另见AC-JB-046 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_014` |
| AC-JB-015 | F-JB-006 | 前台exit后下一命令环境干净。前台到期不失败，命令转入后台，下一命令环境干净；旧后台kill重置前台部分被D-JB-004替代 | 安装包；前台exit／到期参数化；前台运行取消另见AC-JB-032，后台隔离另见AC-JB-048 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_015` |
| AC-JB-016 | F-JB-007 | 超过普通worker期限的后台命令不阻碍普通工具 | 安装包；单worker和文件屏障核对推进 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_016` |
| AC-JB-017 | F-JB-006 | 同批前台Shell写操作保留前后读取屏障 | 安装包；read→bash→read入口屏障及文件结果比对 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_017` |
| AC-JB-018 | F-JB-004 | 停止所属运行工作后普通进程组不再存活 | 安装包；kill／释放／关闭参数化核对真实PID | `tests/integration/test_persistent_shell.py` | `test_ac_jb_018` |
| AC-JB-019 | F-JB-007 | CLI不等后台自然完成仍能关闭剩余命令 | 真实安装CLI文本／JSONL，未放行FIFO仍退出并核对PID | `tests/integration/test_cli_jobs.py` | `test_ac_jb_019` |
| AC-JB-020 | F-JB-001 | 未装控制器时不执行生产方 | 安装包；移除控制器后检查拒绝、事件与执行入口 | `tests/integration/test_jobs.py` | `test_ac_jb_020` |
| AC-JB-021 | F-JB-001 | 无效所有者的登记不产生任务 | 安装包；可信探针提交不存在会话并核对拒绝 | `tests/integration/test_jobs.py` | `test_ac_jb_021` |
| AC-JB-022 | F-JB-001 | 一次性子发起后台登记时前置拒绝 | 安装包；显式一次性提供方检查零生产方执行 | `tests/integration/test_jobs.py` | `test_ac_jb_022` |
| AC-JB-023 | F-JB-001 | 停止中的工作仍占名额直到收口 | 安装包；挂住取消后的清理，核对超额拒绝及结束后复用 | `tests/integration/test_jobs.py` | `test_ac_jb_023` |
| AC-JB-024 | F-JB-003 | 结算和待通知不会被独立读者看到部分提交 | 安装包；结算提交前／后故障注入及同批事实核对 | `tests/integration/test_jobs.py` | `test_ac_jb_024` |
| AC-JB-025 | F-JB-004 | 子释放等待在途通知准入结束后才返回 | 安装包；activation持久屏障与释放交错，核对树可结束 | `tests/integration/test_jobs.py` | `test_ac_jb_025` |
| AC-JB-026 | F-JB-004 | 释放、排空或关闭仅终止所属生命周期范围 | 安装包；两所有者参数化，核对取消计数和另一任务存活 | `tests/integration/test_jobs.py` | `test_ac_jb_026` |
| AC-JB-027 | F-JB-006 | 不同会话的Shell环境独立 | 安装包；两会话变量与目录交错读取 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_027` |
| AC-JB-028 | F-JB-006 | 前台非零退出码和正文精确交回 | 安装包；固定正文与exit 23比对 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_028` |
| AC-JB-029 | F-JB-006 | 取消排队命令不终止正在执行的命令 | 安装宿主原语；前台FIFO挂A、排B并取消，核对A结果和后继状态 | `tests/unit/test_shell_process.py` | `test_ac_jb_029` |
| AC-JB-030 | F-JB-006 | 大输出截断不破坏命令完成判定 | 安装包；超容量、伪正文标记及后继命令核对 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_030` |
| AC-JB-031 | F-JB-004 | 应用关闭回收空闲Shell | 安装包；空闲真实PID关闭前后核对 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_031` |
| AC-JB-032 | F-JB-006 | 前台取消在结果返回前停止命令 | 安装包；执行屏障、中断后核对PID、零后续写及干净环境 | `tests/integration/test_persistent_shell.py` | `test_ac_jb_032` |
| AC-JB-033 | F-JB-006 | 完成控制到达时背压尾输出仍完整归属当前命令 | 安装包平台原语；满队列及延后reader的确定性屏障 | `tests/unit/test_shell_process.py` | `test_ac_jb_033` |
| AC-JB-034 | F-JB-006 | 普通后台writer的输出不进入后继命令 | 安装包平台原语；FIFO控制writer与后继执行 | `tests/unit/test_shell_process.py` | `test_ac_jb_034` |
| AC-JB-035 | F-JB-004 | 执行清理失败不会记录为成功停止 | Lua5.4；取消后的执行错误核对终态、失败事实与封闭准入 | `tests/unit/test_jobs.lua` | `test_ac_jb_035` |
| AC-JB-036 | F-JB-002 | 观察不消耗模型读取游标 | 安装包；观察→读→观察→再读比对相同偏移及空增量 | `tests/integration/test_jobs.py` | `test_ac_jb_036` |
| AC-JB-037 | F-JB-002 | 结算缩环后仍可查询独立最终结果 | 安装包；超环输出完成后核对保留字节和结果 | `tests/integration/test_jobs.py` | `test_ac_jb_037` |
| AC-JB-038 | F-JB-002 | 取消读取等待不停止任务或丢弃其最终结果 | 安装包；读取屏障后取消，再放行生产方并读取结果 | `tests/integration/test_jobs.py` | `test_ac_jb_038` |
| AC-JB-039 | F-JB-002 | 新用户消息结束等待但保留后台执行及最终结果 | 安装包；初始输入不触发，等待后输入触发提前返回 | `tests/integration/test_jobs.py` | `test_ac_jb_039` |
| AC-JB-040 | F-JB-002 | 并发终态读取只消费一次首次结果 | 安装包；双读取及独立观察结果核对 | `tests/integration/test_jobs.py` | `test_ac_jb_040` |
| AC-JB-041 | F-JB-002 | 主动读取片段保留在普通会话事实及压缩输入 | 安装包；唯一已读标记与工具交换、辅助请求比对 | `tests/integration/test_jobs.py` | `test_ac_jb_041` |
| AC-JB-042 | F-JB-003 | 压缩锁期间完成的通知保持待接纳事实 | 安装包；真实压缩屏障中结算，检查替换后待通知 | `tests/integration/test_jobs.py` | `test_ac_jb_042` |
| AC-JB-043 | F-JB-007 | 一次CLI只输出一个最终结果 | 真实安装CLI文本／JSONL，按输出格式计数终帧或正文 | `tests/integration/test_cli_jobs.py` | `test_ac_jb_043` |
| AC-JB-044 | F-JB-001 | 一个会话用满容量不占用另一个会话的名额 | 安装包；首会话满额拒绝后另一会话仍可登记，分别核对列表 | `tests/integration/test_jobs.py` | `test_ac_jb_044` |

原001–019的拆出关系：002→020–022；003→023、044；004→024；006→036–037；007→038–040；009／011的释放竞态→025；010→041–042；011→026；014→027–028；015→029；016→030、033–034；018→031–032、035；019→043。旧编号保持相同结果域，完整覆盖必须包括新增行，不能只跑旧节点。

## 后台独立执行域迁移

[D-JB-004](../../docs/designs/D-JB-004-background-shell-isolation.md)取代旧前后台同PID／局部变量共享／后台取消重置前台的部分，用户已明确批准。原验收全文保留`tests/retired/shell-shared-state/legacy_persistent_shell.py`及SHA256，旧014、015的后台kill分支、029的后台队列场景不作为新语义通过证据；前台持久状态与排队取消要求仍必须验证。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-JB-045 | F-JB-007、F-JB-008 | 后台服务不占前台执行槽 | 真实回环HTTP服务启动后，同owner前台curl在服务存活时完成 | `tests/integration/test_background_shell_isolation.py` | `test_ac_jb_045` |
| AC-JB-046 | F-JB-008 | 启动上下文继承 | 真实Bash核对cwd／带中文多行export继承、独立PID及局部变量不继承 | `tests/integration/test_background_shell_isolation.py` | `test_ac_jb_046` |
| AC-JB-047 | F-JB-006、F-JB-008 | 后台状态不回写 | 后台cd／export结束后核对前台PID、目录及变量仍原值 | `tests/integration/test_background_shell_isolation.py` | `test_ac_jb_047` |
| AC-JB-048 | F-JB-008 | 取消／超时隔离 | 参数化后台停止／执行超时，核对其PID退出但前台环境保留 | `tests/integration/test_background_shell_isolation.py` | `test_ac_jb_048` |
| AC-JB-049 | F-JB-008 | 后台兄弟隔离 | 两后台真实进程同时在途，停止一项后另一项仍运行 | `tests/integration/test_background_shell_isolation.py` | `test_ac_jb_049` |
| AC-JB-050 | F-JB-008 | 受限权限保留 | macOS只读档后台写入拒绝，实际文件不存在且退出码非零 | `tests/integration/test_background_shell_isolation.py` | `test_ac_jb_050` |
| AC-JB-051 | F-JB-006 | 前台未传期限时宿主收到120000毫秒，超过600000毫秒的显式期限按600000执行 | Lua5.4：调用前台 bash，核对默认值与上限 | `tests/unit/test_jobs.lua` | `test_ac_jb_051` |
| AC-JB-052 | F-JB-006 | 前台到期后任务名额已满时，工具返回 `job_limit_reached`，并取消该命令 | Lua5.4：容量为 1 时先占一个后台任务，再让前台返回 promoted，核对取消令牌 | `tests/unit/test_jobs.lua` | `test_ac_jb_052` |

## 2026-12-03后台独立执行修复证据

| 项目 | 真实结果 |
|---|---|
| 现场 | 会话85dce12a8ddc4666a3667c8de7b64fc9公开seq57登记后台HTTP Job、58回执；下一curl停在seq67 tool_started。活进程65533的Bash65992仍运行服务65994；未杀进程或修改数据库 |
| 根因 | 前后台同owner锁共用，服务不退出则前台永远取不到执行槽；timeout在锁内开始计时。本地100ms前台等待501ms仍未结算，非模型／TUI阻塞 |
| 授权 | 用户明确选择后台独立执行；D-JB-004定义cwd／export快照继承和不回写，旧同PID／局部变量继承原文归档，未伪称新包仍满足旧要求 |
| 红灯 | 旧安装包7新增参数化6失败1通过；`/tmp/dsh-lua-background-isolation-red.log` |
| 新边界 | 新7产品全部通过；真实HTTP服务存活时同会话前台curl完成；中文多行export／未导出变量／取消导出环境／后台修改隔离／停止超时兄弟隔离／Seatbelt只读都验证 |
| 最终Shell与权限产品 | 55通过、95.07秒；`/tmp/dsh-lua-background-shell-product-frozen.log` |
| Job回归 | 39通过、67.85秒；`/tmp/dsh-lua-background-job-regression.log`；登记、读游标、通知、压缩及释放边界保留 |
| TUI完整产品 | 197通过、141.32秒；`/tmp/dsh-lua-background-ui-frozen.log`，非全屏打印／问答／续聊原要求保留 |
| 完整内部 | 290通过及172子测试通过、87.17秒；`/tmp/dsh-lua-background-shell-unit-frozen.log`；真实DEBUG trap快照超时／快照父Shell退出后下一前台可继续 |
| Lua5.4 | 12文件通过；`/tmp/dsh-lua-background-lua-final.log`，新增后台显式资源路由断言 |
| 最终wheel | `/tmp/dsh-lua-background-shell-wheel/dsh_lua-0.1.0-py3-none-any.whl`；SHA256 `22b7511ea2845270d946dd9d18417a63ea122eaa039f27dd4f00885ad417444d`；全部Python／Lua源码逐字节一致 |
| 实际入口 | 已安装用户`.venv`同一非可编辑wheel，新增7项通过、7.46秒；`/tmp/dsh-lua-background-user-venv.log`。已运行旧TUI不会热更新，现场恢复需用户安全退出旧进程后重启 |
| 权限边界 | 普通模型无法改owner/token/有效档，宿主确认后台标志与驱动身份；可信Lua自定义插件仍属于现有可信装配，不扩张为不可信代码隔离承诺 |
| 发布边界 | JB50/50、PM12/12锚点完整；全仓32历史失联保留，不放行首版；未提交／推送／发布，不调用真实外部模型，不自动停止用户HTTP服务 |

## 执行记录

完整节点范围由上表逐AC记录，任何同批统计都不能代替逐项验收结论。

2026-12-02 官方模块门禁退出0：`feat_check.sh . JB` 为1模块、44/44、0失联、0幽灵。同日 `feat_check.sh . JB PM` 为2模块、56/56。不带模块的全仓扫描仍退出1：244项AC、39项历史失联、0幽灵，不在本契约放行范围，也未删除。

安装包为项目 `.venv` 的非可编辑wheel，`dsh_lua/__init__.py` 在 `site-packages`，`direct_url.json` 无 editable。wheel SHA256 `bd5d569b5bd89d4b78dfe9ddf73bfe6f3abf891ba9f8bdea745ed64259a7699a`。平台 darwin，Python 3.13.0，pytest 9.2.0。本次 JB 节点全部通过，0失败、0跳过。通过只覆盖 macOS Seatbelt，Linux bwrap 实机未跑。

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-02 | AC-JB-001 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_001 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-002 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_002 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-003 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_003 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-004 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_004 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-005 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_005 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-006 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_006 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-007 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_007 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-008 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_008 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-009 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_009 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-010 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_010 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-011 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_011 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-012 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_012 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-013 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_013 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-014 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_014 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-015 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_015 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-016 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_016 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-017 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_017 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-018 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_018 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-019 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_cli_jobs.py::test_ac_jb_019 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-020 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_020 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-021 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_021 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-022 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_022 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-023 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_023 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-024 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_024 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-025 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_025 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-026 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_026 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-027 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_027 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-028 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_028 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-029 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_029 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-030 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_030 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-031 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_031 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-032 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_persistent_shell.py::test_ac_jb_032 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-033 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/unit/test_shell_process.py::test_ac_jb_033 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-034 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/unit/test_shell_process.py::test_ac_jb_034 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-035 | 通过 | Lua 5.4 退出0：`lua5.4 tests/unit/test_jobs.lua test_ac_jb_035`，输出「后台任务单测通过」 |
| 2026-12-02 | AC-JB-036 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_036 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-037 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_037 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-038 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_038 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-039 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_039 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-040 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_040 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-041 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_041 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-042 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_042 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-043 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_cli_jobs.py::test_ac_jb_043 全部参数PASSED，0 skip |
| 2026-12-02 | AC-JB-044 | 通过 | 非可编辑wheel；pytest --import-mode=importlib tests/integration/test_jobs.py::test_ac_jb_044 全部参数PASSED，0 skip |
| 2026-12-15 | AC-JB-015 | 通过 | 非可编辑 wheel `/tmp/dsh-lua-verify-20261215`；`python -m pytest tests/integration/test_persistent_shell.py::test_ac_jb_015 -q --import-mode=importlib` 2 通过。exit 后环境干净；到期转入后台，下一命令环境干净 |
| 2026-12-15 | AC-JB-051 | 通过 | Lua 5.4 `lua5.4 tests/unit/test_jobs.lua` 退出 0，输出「后台任务单测通过」。未传期限为 120000 毫秒，700000 毫秒按 600000 执行并带 `promote` |
| 2026-12-15 | AC-JB-052 | 通过 | 同上 Lua 5.4 套件退出 0。容量为 1 且已有后台任务时，前台 promoted 返回 `job_limit_reached`，并取消该命令令牌 |

此前存在违反门禁顺序的运行记录：旧27项跨模块测试曾61参数例通过，完整安装包回归曾475项及172子测试通过；日志`bblq6cwdh.output`、`bxu8ys6hg.output`位于本会话工具输出目录。它们只保留为实际回归事实，不代替上表2026-12-02的逐项结果。背压、前台取消、writer、释放准入及清理错误的原始红绿日志同样保留。
