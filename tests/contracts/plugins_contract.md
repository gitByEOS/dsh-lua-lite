# 验收契约：Lua 插件移植

> 功能来源：[插件移植](../../docs/features/plugins.md)；设计：[D-PL-001](../../docs/designs/D-PL-001-lua-cordis-parity.md)
> 先运行 `feat-verify check`；通过后按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后执行`python -m pytest --import-mode=importlib` 加表中 `文件::测试名`。使用真实 Lua 5.4 和公共装配入口，不以 Python 模拟容器替代。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-PL-001 | F-PL-001 | 消费者的激活发生在依赖提供方就绪之后 | 集成：反向列出两个插件，用提供方的就绪屏障捕获激活顺序 | `tests/integration/test_plugins.py` | `test_ac_pl_001` |
| AC-PL-002 | F-PL-001 | 移除 `agent-loop` 提供方后，发布组合无法启动业务 | 集成：应用装配覆盖后启动，断言缺依赖错误及无假模型请求 | `tests/integration/test_plugins.py` | `test_ac_pl_002` |
| AC-PL-003 | F-PL-002 | 替换 `agent-loop` 插件能改变同一公开入口的轮次结果 | 集成：用两个 Lua 提供方执行同一无密钥输入，比较公开终态 | `tests/integration/test_plugins.py` | `test_ac_pl_003` |
| AC-PL-004 | F-PL-002 | 显式隔离工具服务且未提供替代实现时，不回落到根域 | 集成：在根域注册探针工具，在隔离域解析该服务并断言不可见 | `tests/integration/test_plugins.py` | `test_ac_pl_004` |
| AC-PL-005 | F-PL-003 | 注册后激活失败的插件不留下可调用工具 | 集成：先注册探针工具再抛错，从存活的工具服务检查可见项 | `tests/integration/test_plugins.py` | `test_ac_pl_005` |
| AC-PL-006 | F-PL-003 | 依赖者收尾结束之前，提供方仍可被该依赖者调用 | 集成：通过收尾屏障交错卸载，用调用轨迹核对释放顺序 | `tests/integration/test_plugins.py` | `test_ac_pl_006` |
| AC-PL-007 | F-PL-003 | 成功卸载且重复调用卸载后，原注册的清理只执行一次 | 集成：用计数探针核对清理，重新查询原服务注册 | `tests/integration/test_plugins.py` | `test_ac_pl_007` |
| AC-PL-008 | F-PL-004 | `emit` 不等待监听器返回的异步句柄 | 集成：监听器返回未结算句柄，屏障未放行时分派已返回 | `tests/integration/test_plugins.py` | `test_ac_pl_008` |
| AC-PL-009 | F-PL-004 | `bail` 跳过 `false` 并以 `0` 短路 | 集成：顺序注册返回 `false`、`0`、失败探针的监听器 | `tests/integration/test_plugins.py` | `test_ac_pl_009` |
| AC-PL-010 | F-PL-004 | `serial` 等待前序结算，并以空字符串结束后续调用 | 集成：首监听器挂起后返回 `false`，下一项返回空字符串，最后项不得运行 | `tests/integration/test_plugins.py` | `test_ac_pl_010` |
| AC-PL-011 | F-PL-004 | `parallel` 在各监听器都结束后报告聚合失败 | 集成：两个监听器都进入屏障，先放行一个失败，再放行另一个失败，检查错误集合 | `tests/integration/test_plugins.py` | `test_ac_pl_011` |
| AC-PL-012 | F-PL-004 | `waterfall` 监听器不调用 `next()` 时，末端处理器不运行 | 集成：外层监听器返回固定值，末端仅记录是否被调用 | `tests/integration/test_plugins.py` | `test_ac_pl_012` |
| AC-PL-013 | F-PL-004 | `waterfall` 第二次调用 `next()` 被拒绝 | 集成：同一监听器重复委派，断言结构化失败 | `tests/integration/test_plugins.py` | `test_ac_pl_013` |
| AC-PL-014 | F-PL-005 | 更新完成后，新轮次使用覆盖条目选定的实现 | 集成：替换组合中的 Lua 提供方，等待更新完成，再发起下一轮 | `tests/integration/test_plugins.py` | `test_ac_pl_014` |
| AC-PL-015 | F-PL-005 | 启动更新前接纳的轮次不使用下一代插件 | 集成：保持旧轮次挂起并发起更新，放行旧轮次后按代际核对调用轨迹 | `tests/integration/test_plugins.py` | `test_ac_pl_015` |
| AC-PL-016 | F-PL-006 | 候选提交中的新增、修改与移除均能查到处置项 | 集成：使用带三种差异的固定上游清单，核对版本对账结果 | `tests/integration/test_plugins.py` | `test_ac_pl_016` |
| AC-PL-017 | F-PL-006 | 缺一项上游处置时，审计水位保持不变 | 集成：从有效差异记录移除一个条目，检查审计门禁拒绝 | `tests/integration/test_plugins.py` | `test_ac_pl_017` |
| AC-PL-018 | F-PL-006 | 已承诺的行为对照失败时，发布水位保持不变 | 集成：改变两端夹具中一个已覆盖终态，检查发布门禁拒绝 | `tests/integration/test_plugins.py` | `test_ac_pl_018` |
| AC-PL-019 | F-PL-006 | 已承诺的上游变更标为待移植时，发布水位保持不变 | 集成：用无遗漏的差异记录将一个承诺范围内的改动标为待移植，检查发布门禁拒绝 | `tests/integration/test_plugins.py` | `test_ac_pl_019` |
| AC-PL-020 | F-PL-006 | 同一无密钥输入在两端实际发布入口产生等价的已承诺轮次轨迹 | 对照集成：用同一固定模型响应驱动上游 `dsh --profile sdk-minimal` 与本地发布 CLI，比较用户输入、助手正文与成功终态的相对顺序；不比较生成 ID 和时间 | `tests/integration/test_plugins.py` | `test_ac_pl_020` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 只有设计与映射，尚无 Lua Cordis 实现或测试锚点 |
| 2026-11-25 | AC-PL-016–020 | 对账切片通过 | 固定 Git 对象验证清单，使用从上游 `4b399c39a6` 构建的 `dsh --profile sdk-minimal`、安装版 `dsh-lua` 和只允许回环的固定模型夹具验证单轮文本。未验证其余插件契约或推进发布水位 |
| 2026-11-27 | AC-PL-001–015 | 未执行（锚点失联） | Cordis 行为已有 `tests/unit/test_{context,fiber,events,loader}.lua`，但测试名不含 `ac_pl_*`，不能把 F-PL-001–005 标 ✓ |
