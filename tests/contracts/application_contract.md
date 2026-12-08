# 验收契约：可嵌入应用接口

> 功能来源：[应用接口](../../docs/features/application.md)；设计：[D-AP-001](../../docs/designs/D-AP-001-embeddable-application.md)
> 先运行 `feat-verify check`；通过后，在项目根目录按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后执行`python -m pytest --import-mode=importlib` 加表中 `文件::测试名`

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
| AC-AP-011 | F-AP-008 | 迟读旧轮句柄不包含子通知触发的新父turn事实 | 安装版嵌入：父首turn结束、子完成唤醒父后续turn后再消费旧句柄，核对旧终态水位和来源过滤；树观察可独立看到后续事实 | `tests/integration/test_application.py` | `test_ac_ap_011` |
| AC-AP-012 | F-AP-009 | 根idle但子或通知未结束时树wait不返回，水位稳定后才完成 | 安装版嵌入：依次挂起子清理、通知入箱与父再唤醒，关闭观察不取消；wait覆盖后续自动turn并保持两树隔离 | `tests/integration/test_application.py` | `test_ac_ap_012` |

## 持久查询与续轮验收

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-AP-013 | F-AP-010 | history profile不配置模型、不创建Agent或worker，仍能读取原根子会话并按同一规则发起导出 | 安装包：记录backend产物，换新应用装配history；执行入口捕获器遇调用即失败，比较嵌入查询与CLI查询的同水位事实 | `tests/integration/test_application.py` | `test_ac_ap_013` |
| AC-AP-014 | F-AP-011 | 新进程显式提交既有根ID时保留已提交上下文并创建新turn，子ID仍拒绝 | 安装包双进程：首进程完成根子任务，次进程继续根并捕获实际模型输入；另以子ID请求，核对subagent_not_resumable及零新增模型调用 | `tests/integration/test_application.py` | `test_ac_ap_014` |
| AC-AP-015 | F-AP-010 | 查询参数含跨项目session、未知字段或无效游标时明确拒绝，不泄漏别项目历史 | 安装包：同home双项目，正式invoke查询逐项核对结构化错误、零执行／零历史修改；旧observe传输游标不被冒充持久游标 | `tests/integration/test_application.py` | `test_ac_ap_015` |

无workspace持久绑定由AC-PS-024验证；零Lua请求重建由AC-PS-013／014验证，不将一般历史查询错误扩大为禁止运行Lua纯查询服务。当前AP-013–015已有测试锚点；本轮将AP-014修成真正双进程，门禁仍阻塞，不写空测试消除失联、不将存在锚点当通过。历史执行记录按原日期保留。

## 退役清单

编号只增不减、不复用；原要求由Git追溯，退役不计通过。

| 退役标号 | 退役原因 |
|---|---|
| AC-AP-010 | 异步协议重构，旧轮句柄不再包含全部后代；由AC-AP-011–012验证 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无应用实现及测试锚点 |
| 2026-11-27 | AC-AP-001、AC-AP-004–007、AC-AP-009 | 切片通过 | 安装环境 `pytest` 6 项通过：嵌入一轮、独立 `result()`、关闭观察不取消、同会话忙碌、关闭后拒新轮、按 ID 查询待审。AC-AP-002／003／008／010 当时仍无测试名实现 |
| 2026-11-27 | AC-AP-010 | 文档退役，非通过 | 原文与编号保留；异步子通知后的单轮／树边界由011–012承接 |
| 2026-11-30 | AC-AP-013–015 | 未执行 | 无对应测试锚点，未运行产品验收 |
| 2026-12-02 | AC-AP-013–015 | 阻塞，未执行 | 锚点现已存在；AP-014改为独立解释器间续聊与拒子，尚未运行。全量门禁247项、38失联；AP匹配12/15，不绕过前置门禁；见[TUI前核验](../../docs/upstream/tui-readiness.md) |
| 2026-11-27 | AC-AP-011–012 | 安装包切片通过，优菈Pass | 旧轮句柄固定边界、关闭观察不取消子、树wait等待子通知触发后续父turn通过；171项、41子测试完整独立回归，22个010 AC匹配。公开子会话续轮明确拒绝，不覆写子身份或权限；持久关闭AC-AP-008及退役010不计通过 |

## 2026-12-03授权简化退役后的安装版验收

用户明确授权两列退役清单、同因合并及Git追溯；官方脚本仅排除清单中的旧编号，不计退役通过。CL／PM／PS／AP／SA现行125/125、0失联、0幽灵、退出0后，重新构建并安装wheel[cli]，再执行全部30个AC共42个参数化节点，42通过、0skip、56.68秒。旧阻塞与诊断记录保留，不追认通过。

解释器`/tmp/dsh-lua-task018-authorized-verify/bin/python`；非可编辑安装，76个Python／Lua文件与wheel及源码一致，无TUI框架。wheel SHA256 `b9c117429a574cfde4ac8f0414305a467971448b8e5289dba84bc475521f2781`。原始命令、前置门禁、JUnit和时序／指纹核验见项目`.claude/task018-authorized-acceptance/`。

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-AP-013 | 安装版通过 | `tests/integration/test_application.py::test_ac_ap_013`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-AP-014 | 安装版通过 | `tests/integration/test_application.py::test_ac_ap_014`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-AP-015 | 安装版通过 | `tests/integration/test_application.py::test_ac_ap_015`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-AP-002 | 安装版通过 | `tests/integration/test_application.py::test_ac_ap_002`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-AP-003 | 安装版通过 | `tests/integration/test_application.py::test_ac_ap_003`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
