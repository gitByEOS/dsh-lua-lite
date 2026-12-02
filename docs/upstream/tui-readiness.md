# TUI 前功能核验与上游参考

## 核验范围

2026-12-02 对照当前本地提交 `aadabfe` 与工作区草稿，只核对 TUI 前的 CLI、持久查询与恢复边界，不实现 TUI，不宣称首版发布或双端动态等价。

| 参考仓库 | 只读基线 | 用途 |
|---|---|---|
| DeepSeek Harness | `4b399c39a6d1479cd84ca591b4d7c88e24d38a96` | 插件边界、Web 会话提交／跟随／取消／历史／导出／审批 |
| JiuwenSwarm | `4bf143963a4dafa2202620a825a76c6dedc6a310` | 终端输入、视图状态、预览与历史合并、工具／子代理展示、交互审批 |

本页为源码核验与证据索引，不是第二份任务队列；任务状态只在 [task.md](../task.md)。

## 上游能力与本地差异

### JiuwenSwarm TUI

源码根为 `../jiuwenswarm/jiuwenswarm/channels/tui/frontend`，不是仓库根下的 `channels/tui`。

| 能力 | 上游证据（相对于参考仓库） | 本地承接与边界 |
|---|---|---|
| 终端入口与渲染 | `jiuwenswarm/channels/tui/frontend/src/index.ts`；`package.json` 使用 `@mariozechner/pi-tui`、chalk | 只借输入／渲染分层，不引入 Node 渲染运行时或照搬组件 |
| 输入、视图状态和历史 | `src/app-state.ts`、`src/core/session-state.ts`、`src/core/history-parser.ts`、`src/core/transcript-timeline.ts` | TUI 持有视图模型，Lua 服务持有业务事实；预览不是历史，按来源和持久游标去重 |
| 分页与实时合并 | `src/core/event-handlers.ts` 的 history.get 页元数据／完成回调 | 后端已有 `read_events`／`read_tree_events` 页读取；不能把运行期 observe 游标当持久 event_id |
| 通信 | `src/core/ws-client.ts`、`src/core/protocol.ts` 为 req／res／event WebSocket 帧 | 本地直接嵌入 Application；不移植 Gateway、WS server 或远程认证 |
| 取消 | `src/ui/keymap.ts`、`src/core/commands/builtins/cancel.ts` 发送 chat.interrupt | 本地 `cancel_turn`／`interrupt_agent` 只停指定 Agent 当前轮；`stop_tree` 才排空请求树，不能混为一个按钮语义 |
| 工具与审批 | `src/ui/components/tools/`、`src/app-state.ts` 待审状态、`src/core/event-handlers.ts` 相关事件 | `get_approval`／`respond_approval` 已有嵌入接口；审批卡片和键盘答复由 TUI 任务实现，CLI 不读 stdin |

### DSH Web

`apps/web` 是前端；Web Host、静态资源挂载和会话服务在包组合中提供，不是可以整体移植的一个 UI 模块。

| 能力 | 上游证据（相对于参考仓库） | 本地承接与有意差异 |
|---|---|---|
| Web Host 装配 | `packages/bundle/web-app/src/index.ts`；`packages/host/webserver/src/index.ts` | 不提供 HTTP Host／App Server；CLI、TUI 独立调用同一后端 |
| prompt 与 cancel | `packages/api/session-controller/src/client/sessions/session.ts` | 根 `start_turn` 新轮或续聊；CLI SIGINT 停本请求树，不提供长期双工协议 |
| 快照与 follow | `packages/api/session-controller/src/web/controller.ts`、`src/client/transport.ts` | 运行 `observe` 和持久查询分开；只读 history 不激活 Agent、不修复历史 |
| 历史列表与投影 | `packages/api/session-controller/src/list.ts`、`src/history/controller.ts` | `list_sessions`、`read_session`、`read_tree_events`；只公开脱敏事实，不在 Python 再建投影内核 |
| 导出 | `packages/session-query/session-log-export/src/index.ts`、`src/archive.ts` | 本地同水位 manifest 目录＋附件完整校验＋原子发布，不沿用 ZIP 或缺失附件降级成功 |
| 审批 | `packages/interaction/user-approval/src/index.ts` | Lua 策略决定 allow／deny／requires_approval；CLI 是拒绝答复者，嵌入／TUI 才交互 |

上述为静态源码对账，本轮未运行两端发布入口对照，不能更新动态等价或发布水位。

## 交接说法与源码核验

| 项目 | 交接中的状态 | 当前源码与测试实际情况 |
|---|---|---|
| F-CL-001／014／015 | 待实现提交、历史和导出 | `channels/cli/__init__.py` 已含 run／history／export；`test_cli_persistence.py` 已有001／002／030–034等节点，不重复实现 |
| F-PS-001／004／010 | 待实现持久历史 | `session_query`、`history_application` 与 ProjectStore 查询已有；PS-001／002／006／007／019／020存在真实进程用例 |
| F-AP-010／011 | 待实现查询与续轮 | history profile 与根恢复已有；AP-014原来只重开同进程应用，不满足“双进程”验收，本轮改为两个独立解释器，尚未动态执行 |
| F-SA-014 | 待实现中断子执行恢复 | `session_recovery.lua` 与 SA-009／024已有；模型零调用、旧回执不变及activation中断已有断言，未补造实现或通过记录 |
| F-CL-005 | 未验收非交互拒绝 | 渠道已有拒绝逻辑，但默认策略没有requires_approval配置路径；本轮补显式配置和Lua策略校验及AC-CL-010测试 |
| F-CL-003 | 输出帧未完整验收 | 后续接纳先改名turn_accepted、又被Output包装成event；本轮修正为顶层帧并保留真实来源 |

## 本轮实现变化

| 修改前 | 修改后 | 保障 |
|---|---|---|
| CLI不能提交普通插件覆盖配置 | `run --config` 显式加载JSON的user_overlay／caller_overlay | 只允许数据；不加载workspace隐式配置，不导入源码；Lua Loader仍负责插件与配置语义 |
| permission-policy没有配置校验 | `config.tools` 映射已知工具到allow／deny／requires_approval | 操作类别不符拒绝，model不可配置，不扩大宿主文件权限 |
| turn_accepted进入event负载 | 保留顶层turn_accepted | 根accepted仍唯一、来源与version=1不变，根子正文隔离不变 |
| AP-014以同进程重开代替冷续聊 | 两个独立Python进程，续根与拒子均在第二进程核对 | 不注入源码路径、保留已提交上下文；该产品测试仍未执行 |

配置字段、限额及拒绝结果统一见[命令行功能清单](../features/cli.md#显式装配配置)；本页不维护第二份公开规格，设计只说明选择这些边界的依据。

## 门禁与验证证据

### 官方锚点检查

当前会话的 `rg` 由交互shell函数提供，子bash中没有独立rg命令；直接执行官方脚本会误报“未找到契约AC，跳过校验”。本轮先 `export -f rg` 再运行同一个官方脚本，没有改门禁或忽略范围。

| 时点／范围 | 契约AC | 已匹配 | 失联 | 幽灵 | 结论 |
|---|---:|---:|---:|---:|---|
| 本轮基线，全量 | 245 | 206 | 39 | 0 | 不通过 |
| 新增AC-CL-010、035、036后，全量 | 247 | 209 | 38 | 0 | 不通过 |
| CL模块 | 36 | 35 | 1 | 0 | 退役AC-CL-008仍失联，不通过 |

失联明细：AP-002／003／010；CL-008；PL-001–015；PS-004／005；RT-001–005；SA-001–005／008；UI-001–006。退役编号不删除、不以空测试占位，TUI未实现项不提前实现。首版门禁适用范围归TASK-013处理，本轮不修改全局规则。

### 安装包与内部验证

| 项目 | 实际证据 |
|---|---|
| 构建 | `uv build --offline --wheel`，未使用可编辑安装，未访问外部模型或发布服务 |
| 最终候选包 | `/tmp/dsh-lua-task018-final-wheels/dsh_lua-0.1.0-py3-none-any.whl` |
| SHA-256 | `33b74787563c2619bb2aa340ed204f169eb7a9d61fa6177ddfeda5386af54f4c` |
| 独立环境 | `/tmp/dsh-lua-task018-verify`，Python3.13.12、lupa2.8；包从该环境site-packages导入 |
| 红测 | 新配置／接纳帧19项对旧安装全部失败；Lua configured_policy对旧插件失败；随后最小实现使对应单测通过 |
| Python内部回归 | 最终候选安装包187项＋172子测试通过，0 skip，耗时44.07秒；新增配置模块34项覆盖读取、拒绝、透传、输出、自动拒绝与Lua装配层次；不含产品验收 |
| Python回归日志 | `/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/b7a1wxuzd.output` |
| Lua回归日志 | `/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/bxkkhmq9x.output` |
| Lua5.4回归 | `tests/unit/test_*.lua`共11个文件全部通过，含新增configured_policy |
| 静态检查 | CLI／配置／CLI持久化／应用／持久化／子代理六文件共133个参数化节点可收集，新增010／035／036及重写AP-014均在内；只收集未执行；日志`/tmp/dsh-lua-task018-collection.log`；compileall与git diff --check通过 |

### 产品验收阻塞

[CLI](../../tests/contracts/cli_contract.md)、[应用](../../tests/contracts/application_contract.md)、[持久化](../../tests/contracts/persistence_contract.md)契约要求先通过官方门禁。门禁失败后，本轮未执行这些产品节点，也未将内部单测称作产品通过。

| 目标 | 有效测试锚点 | 本轮产品执行结论 |
|---|---|---|
| F-CL-001 | CL-001／002／034 | 阻塞，未执行 |
| F-CL-003 | CL-005／006／007 | 阻塞，未执行 |
| F-CL-004 | CL-009／027；008退役保留 | 阻塞，未执行 |
| F-CL-005 | 新增CL-010 | 阻塞，未执行 |
| F-CL-006 | CL-011 | 阻塞，未执行 |
| F-CL-014 | CL-030／031 | 阻塞，未执行 |
| F-CL-015 | CL-032／033 | 阻塞，未执行 |
| F-CL-016 | CL-035／036及拆分新增037 | 阻塞，未执行 |
| F-PS-001／004／010 | PS-001／002／006／007／019／020 | 阻塞，未执行 |
| F-AP-010／011 | AP-013／014／015 | 阻塞，未执行 |
| F-SA-014 | SA-009／024 | 阻塞，未执行 |

实现已经补齐不等于TUI前验收完成；相关F维持×，TASK-018仍进行中。此前未获提交授权时未暂存、提交或推送；用户后续授权的本地交付见下节，不改变验收结论。

## 追溯规范整改

本节记录后续整改，不改写上轮实施顺序或历史测试证据；上轮先实现后补F与AC的事实不能追认为合规。

| 原问题 | 本轮整改 | 验证边界 |
|---|---|---|
| D-CL与D-PM新增段混入配置规格 | D保留显式纯数据、复用Lua校验、权限分层的取舍；公开字段、限额和拒绝结果归入CLI功能清单 | 功能规格保持原要求，不修改产品源码 |
| AC-CL-036混合覆盖优先级和文件权限 | 036保留优先级结果，新增037承接原权限保护结果 | 两组原覆盖场景及全部原断言保留，037额外显式配置放行写工具 |
| 单测试承载两个独立结果 | 036和037各自只核对一个结果，共用非测试准备函数 | AST检查确认单AC主锚点，配置测试共15个节点可收集；未执行产品测试 |
| 文档重复维护配置规格 | 本页改为引用功能清单 | 不再另列第二份配置约束 |

本轮官方受影响模块CL／PM门禁：49项、48匹配、1失联、0幽灵；CL为36/37，PM为12/12，失联仍为退役AC-CL-008。门禁失败后未执行产品节点；035／036／037均不计通过，F-CL-016保持×。上方247项全量与187项内部回归为上轮历史证据，不冒充本轮重跑结果。

## 本地提交交付

用户随后明确授权清空交接、提交并合入master；不推送、不发布。交付分支为 `implementation/task018-cli-readiness`，本次交付不将TASK-018或相关F标为验收完成。

| 提交前复核 | 结果 |
|---|---|
| 候选wheel与源码 | 逐字节核对三个CLI模块及Lua策略，与前述SHA-256候选包一致 |
| 安装包内部回归 | 187项及172子测试通过，0skip，51.72秒；日志`/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/b5blj8i05.output` |
| Lua5.4内部回归 | 11个文件全部通过；日志`/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/bofxgl9mb.output` |
| 官方模块门禁 | CL／PM为48/49匹配，仍缺退役008；未执行产品验收 |
| 交接 | 按用户要求清空progress各节，未完成验收与证据保留在本页及契约 |

本地提交与合并只交付实现、测试和记录，不是TUI前或首版产品放行。
