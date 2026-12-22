# 验收契约：权限三态与预设

> 功能描述来源：[权限](../../docs/features/permission.md)
> 设计方案来源：[D-PM-001](../../docs/designs/D-PM-001-sandbox-presets.md)、[D-PM-004](../../docs/designs/D-PM-004-extra-writable-dirs.md)
> 每个测试主锚点只绑定一个AC；配置及平台边界以功能和设计为准，契约只维护验证映射。

## 执行方式与门禁

先在仓库根执行`bash "$HOME/.claude/skills/feat-verify/scripts/feat_check.sh" . PM`。官方脚本给出模块时只核对该模块的失联与幽灵，本模块失联即停。不带模块的全仓扫描仍会因历史失联退出1；不得删AC消除，也不得用自写过滤代替官方模块参数。门禁通过后用非可编辑wheel、真实系统Bash和发布CLI执行对应文件及测试名，按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后使用`python -m pytest --import-mode=importlib`。平台／环境阻塞及skip不计通过；模拟runner故障只证明拒绝路径，不能证明真实隔离。Linux bwrap实机不能由macOS Seatbelt或参数检查代替。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目（可观测结果） | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-PM-001 | F-PM-001 | 同一命令在三档下符合对应路径写边界 | 安装包真实Bash；根内、绝对根外、父路径、链接及子解释器哨兵矩阵 | `tests/integration/test_permission.py` | `test_ac_pm_001` |
| AC-PM-002 | F-PM-001 | 隔离能力不可用时无用户命令副作用 | 安装包；仅在固定支持探测注入缺失／非零／超时，核对无登记与写入 | `tests/integration/test_permission.py` | `test_ac_pm_002` |
| AC-PM-003 | F-PM-002 | 预设与显式双值执行结果相同 | 安装包；两种输入独立应用执行同一命令后比对结果 | `tests/integration/test_permission.py` | `test_ac_pm_003` |
| AC-PM-004 | F-PM-002、F-PM-003 | ask答复不允许越过当前沙箱写边界 | 安装包；待审屏障及allow／deny／取消后文件比对 | `tests/integration/test_permission.py` | `test_ac_pm_004` |
| AC-PM-005 | F-PM-003 | 嵌入方省略配置时获得默认只读配置 | 安装包；公开有效配置与只读工具结果核对 | `tests/integration/test_permission.py` | `test_ac_pm_005` |
| AC-PM-006 | F-PM-001 | 新低档应用不能复用旧full Shell权限或环境 | 两个安装包应用；关闭后恢复原会话，检查PID、环境及根外哨兵 | `tests/integration/test_permission.py` | `test_ac_pm_006` |
| AC-PM-007 | F-PM-002 | 策略拒绝时用户命令不产生任务或文件 | 安装包；真实工具入口及固定deny策略 | `tests/integration/test_permission.py` | `test_ac_pm_007` |
| AC-PM-008 | F-PM-002 | 非法或冲突配置在模型与用户执行前拒绝 | 安装包；未知预设、非法值、显式冲突参数化检查 | `tests/integration/test_permission.py` | `test_ac_pm_008` |
| AC-PM-009 | F-PM-002 | never直接拒绝待审请求且不发送询问 | 安装包；requires_approval策略下检查帧与零文件写入 | `tests/integration/test_permission.py` | `test_ac_pm_009` |
| AC-PM-010 | F-PM-002 | 子代理不能交互批准待审命令 | 安装包；子工具真实调用后核对拒绝结果及零文件 | `tests/integration/test_permission.py` | `test_ac_pm_010` |
| AC-PM-011 | F-PM-001 | 可写档不扩大既有有限文件接口的路径范围 | 安装包；两可写档编辑合法文件后尝试父路径写入 | `tests/integration/test_permission.py` | `test_ac_pm_011` |
| AC-PM-012 | F-PM-003 | CLI省略权限参数时拒绝文件写入 | 真实安装CLI及回环模型；核对工具拒绝与零文件 | `tests/integration/test_permission.py` | `test_ac_pm_012` |
| AC-PM-013 | F-PM-004 | 链接工作区在 `workspace-write` 额外绑定仓库 `.git`，`read-only` 不绑定。符号链接不授权 | 单元：构造 `gitdir:` 文件和符号链接，核对 Seatbelt 与 bwrap 参数 | `tests/unit/test_sandbox.py` | `test_ac_pm_013_linked_worktree_git_directory_is_writable_only_in_workspace_write` |
| AC-PM-014 | F-PM-005 | `workspace-write` 能在 `/tmp` 实路径和每用户临时目录各新建一个文件，`read-only` 两处都不能 | 本机真实 Bash：两档分别写入这两处，再核对文件是否出现 | `tests/unit/test_sandbox.py` | `test_ac_pm_014` |
| AC-PM-015 | F-PM-005 | Linux `workspace-write` 的参数包含容器内 `--tmpfs /tmp`，且不绑定宿主临时目录。`read-only` 没有这块临时文件系统 | 单元：核对 bwrap 参数，不启动 bwrap | `tests/unit/test_sandbox.py` | `test_ac_pm_015` |
| AC-PM-016 | F-PM-006 | `workspace-write` 带两个额外目录时，Bash 能在这两处新建文件，未点名的根外目录不能写 | 本机真实 Bash：写入两个额外目录和一处未点名目录 | `tests/unit/test_sandbox.py` | `test_ac_pm_016` |
| AC-PM-017 | F-PM-006 | `read-only` 即使带了额外目录，也不能在该目录新建文件 | 本机真实 Bash：只读档写入额外目录 | `tests/unit/test_sandbox.py` | `test_ac_pm_017` |
| AC-PM-018 | F-PM-006 | 额外目录缺失、是文件或是符号链接时，打开应用前拒绝 | 单元：三类非法路径分别构造 Sandbox | `tests/unit/test_sandbox.py` | `test_ac_pm_018` |
| AC-PM-019 | F-PM-006 | Linux `workspace-write` 绑定额外目录，`read-only` 不绑定 | 单元：核对 bwrap 参数，不启动 bwrap | `tests/unit/test_sandbox.py` | `test_ac_pm_019` |

旧002拆出007，003拆出008，004拆出009–010，005拆出011–012；旧编号保留原结果域，不复用或删除。父子创建与恢复仅引用[子代理契约](subagents_contract.md)中的本轮新增映射，旧历史节点不在本轮整改范围。

## 执行记录

2026-12-02 官方模块门禁退出0：`feat_check.sh . PM` 为1模块、12/12、0失联、0幽灵。不带模块的全仓扫描仍退出1：244项AC、39项历史失联、0幽灵，未删除。

安装包为项目 `.venv` 的非可编辑wheel，`dsh_lua/__init__.py` 在 `site-packages`，`direct_url.json` 无 editable。wheel SHA256 `bd5d569b5bd89d4b78dfe9ddf73bfe6f3abf891ba9f8bdea745ed64259a7699a`。平台 darwin，Python 3.13.0，pytest 9.2.0，`--import-mode=importlib`。12个PM节点全部PASSED，0失败、0跳过。真实文件效果来自 macOS Seatbelt。Linux bwrap 只核对了启动参数，没有实机，仍不能把本次通过写成 Linux 强制执行已验收。

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-02 | AC-PM-001 | 通过 | 非可编辑wheel；真实Bash三档路径写矩阵 `tests/integration/test_permission.py::test_ac_pm_001` PASSED。平台 darwin |
| 2026-12-02 | AC-PM-002 | 通过 | 非可编辑wheel；`test_ac_pm_002` 的 missing／nonzero／timeout 全部PASSED，0 skip |
| 2026-12-02 | AC-PM-003 | 通过 | 非可编辑wheel；`test_ac_pm_003` 全部参数PASSED，0 skip |
| 2026-12-02 | AC-PM-004 | 通过 | 非可编辑wheel；`test_ac_pm_004` 全部参数PASSED，0 skip |
| 2026-12-02 | AC-PM-005 | 通过 | 非可编辑wheel；`test_ac_pm_005` PASSED，0 skip |
| 2026-12-02 | AC-PM-006 | 通过 | 非可编辑wheel；`test_ac_pm_006` PASSED，0 skip |
| 2026-12-02 | AC-PM-007 | 通过 | 非可编辑wheel；`test_ac_pm_007` PASSED，0 skip |
| 2026-12-02 | AC-PM-008 | 通过 | 非可编辑wheel；`test_ac_pm_008` PASSED，0 skip |
| 2026-12-02 | AC-PM-009 | 通过 | 非可编辑wheel；`test_ac_pm_009` PASSED，0 skip |
| 2026-12-02 | AC-PM-010 | 通过 | 非可编辑wheel；`test_ac_pm_010` PASSED，0 skip |
| 2026-12-02 | AC-PM-011 | 通过 | 非可编辑wheel；`test_ac_pm_011` 全部参数PASSED，0 skip |
| 2026-12-02 | AC-PM-012 | 通过 | 非可编辑wheel与发布CLI；`test_ac_pm_012` PASSED，0 skip |
| 2026-12-15 | AC-PM-014、AC-PM-015 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_sandbox.py -q` 11 通过。darwin 真实 Bash：`workspace-write` 写入 `/private/tmp` 与 `/var/folders/.../T`，`read-only` 两处都不出现文件。Linux 只核对参数：可写档有 `--tmpfs /tmp`，不绑定宿主临时目录；只读档没有这块临时文件系统。未重跑安装包，Linux bwrap 无实机 |
| 2026-12-22 | AC-PM-016–019 | 通过 | 官方 PM 锚点 19/19。可编辑环境 `pytest tests/unit/test_sandbox.py tests/unit/test_chat_web.py` 30 通过。darwin 真实 Bash：可写档写入两个额外目录，未点名的家目录路径不能写；只读档带额外目录仍不能写。非法路径打开前拒绝。Linux 只核对 bwrap 绑定参数。未重跑安装包，Linux bwrap 无实机 |
| 2026-12-22 | AC-PM-016–019 | 通过 | 字段改为 `extra_writable_dirs` 后重跑同一组测试，30 通过。未重跑安装包 |

此前跨模块61场景及完整475项／172子测试的运行事实保留在原日志，不代替上表。Linux bwrap 没有实机证据，仍是独立环境阻塞，不可由 macOS 或参数单测替代。
