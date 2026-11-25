# DSH Lua、Agent Core 与 Codex 三方对照

> 历史调研：下文的本地规划与选型已被[四项核心诉求](../core-requirements.md)取代。Codex 不再作为架构依据；Agent Core 仅作嵌入参考。

这份记录以 [Codex App Server 对照基线](codex-app-server.md) 为产品接口证据，以相邻 `agent-core` 仓库的 `f152a3a429dccaf550c4f23ff4d332029c0dd62b` 为 Python 实现基线，以 [DSH Lua 规划](../../README.md#文档索引) 为候选架构。三列不是同一类证据：Codex 是公开协议，Agent Core 是静态源码证据，DSH Lua 是尚未实现的规划；未运行对照产品或测试。

## 综合结论

Codex 适合做产品接口参照，Agent Core 适合做 Python 实现参照，二者都不适合直接作为 DSH Lua 首版的功能清单。纯 Python 也能实现这些调度与持久化约束；Lua 的额外成本应由声明式注册和协程编排的收益证明。宿主 API 的暴露范围由桥接层限制，失控插件能单独回收靠独立进程，不是 Lua 的语言保证。保留事件库、调度器和许可的单一所有者，优先借鉴 Agent Core 的启停、批次屏障与交互检查点；需要第二个客户端时再用 Codex 校验协议边界。

## 比较原则

- 协议方法证明客户端可表达一项操作，不证明产品内部用什么持久化或调度策略
- Python 库中存在执行器、协议适配器或测试，不等于默认启动路径启用它，也不等于具备进程级隔离或产品级兼容
- 两种架构覆盖同一能力时先比较失效语义，例如工具真正重叠、取消范围、终态提交顺序和恢复是否重执行，而不是比较类数或接口数
- 相邻 `agent-core` 的既有未跟踪原型和文档改动不计入跟踪源码能力；未找到证据仅表示本次没有确认

## 三方能力对照

| 能力 | Codex App Server | Agent Core | DSH Lua 规划 |
|---|---|---|---|
| 入口与客户端 | JSON-RPC 握手、会话订阅、流式事件 | 有已声明的 CLI、A2A 客户端／服务适配器及 Teams MCP 入口；这些入口不是 Codex 通用会话协议 [安装元数据](../../../agent-core/pyproject.toml#L202-L212) | 同进程 TUI，通过宿主 API 拉取持久事件、消费实时预览 |
| 取消与宿主启停 | `turn/interrupt` 取消指定轮次，`turn/steer` 给活跃轮次追加输入 | `NativeHarness` 有启动等待与停止清理；前台流断连只取消本轮任务，显式 `DeepAgent.abort` 还释放会话所属子代理的控制 [宿主](../../../agent-core/openjiuwen/agent_teams/harness/native_harness.py#L437-L474) · [中断](../../../agent-core/openjiuwen/harness/deep_agent.py#L3681-L3765) | 已规划指定轮次及子代理取消，尚未定义宿主级就绪、拒绝新工作和有界退出 |
| 并发结算 | 公开工具项开始、完成和增量事件；这些接口不说明执行许可或并发策略 | `AbilityManager` 用 `asyncio.gather` 并发推进不同资源，同资源顺序执行，非并行工具形成独占屏障，结果仍按原位置组装；已有取消处理中不交付原始结果的测试。协程重叠不代表 CPU 并行或 Lua 进程隔离 [调度](../../../agent-core/openjiuwen/core/single_agent/ability_manager.py#L503-L589) · [结算测试](../../../agent-core/tests/unit_tests/core/single_agent/test_ability_manager_tool_results.py#L154-L215) | 同插件通过独立 worker 重叠，保留原批次顺序并拒绝迟到结果；借鉴独占屏障，不照搬未知资源默认并行 |
| 会话恢复 | 公开恢复、读取、分叉、压缩和 `thread/revert`；不据此推断数据库事务 | ReAct 中断后清理上下文、保存并按会话所有权提交；检查点用于续接，不等于按事件重放模型输入 [中断后保存](../../../agent-core/openjiuwen/core/single_agent/agents/react_agent.py#L3692-L3809) · [检查点测试](../../../agent-core/tests/unit_tests/agent_teams/harness/test_interrupt_checkpoint.py#L57-L100) | 项目级 SQLite 为真源；父子终态同事务、历史重放不执行模型或工具，崩溃修复不自动重发 |
| 本地委派 | 本轮协议对照未核实父子任务归属和取消顺序 | `SubagentControl.spawn` 管理容量与父会话归属，`wait` 有截止时间，并回收剩余等待任务；有 `spawn`／`wait` 不等于子终态与父结果同事务 [委派](../../../agent-core/openjiuwen/harness/subagent_runtime/control.py#L152-L203) · [等待](../../../agent-core/openjiuwen/harness/subagent_runtime/control.py#L222-L268) | 根轮次拥有子代理，委派等待不占执行许可；不迁跨轮驻留和 Teams |
| 文件与命令 | 工作区文件接口、沙箱命令、输出与 PTY | Bash 工具通过注入的系统操作后端执行；沙箱后端定义普通、流式和后台执行。这证明有后端选择，不证明默认 CLI 的全部调用都受系统级隔离 [Bash](../../../agent-core/openjiuwen/harness/tools/shell/bash/_tool.py#L184-L215) · [后端](../../../agent-core/openjiuwen/core/sys_operation/sandbox/shell_operation.py#L19-L66) | 仅受控文本读取；如做编码助手，再设计补丁和受限命令，不先做持久 PTY |
| 审批 | 命令、文件变更及权限审批，另有通用问答 | 技能授权适用一次或会话许可；会话许可限定内置技能，无效答复拒绝。该策略只证明技能审批，不是所有命令共用的授权模型 [技能授权](../../../agent-core/openjiuwen/harness/rails/skills/skill_authorization_rail.py#L1195-L1235) | 已规划逐次校验与 TUI 拒绝；还缺绑定对象、许可范围、超时与持久审计 |
| 扩展生态 | 技能、MCP、插件目录和安装，动态工具注册为实验项 | 存在 stdio 和 Streamable HTTP MCP 客户端，可发现与调用工具；不据此推断插件市场或某个默认启动路径已经接入 [stdio](../../../agent-core/openjiuwen/core/foundation/tool/mcp/client/stdio_client.py#L85-L115) · [HTTP](../../../agent-core/openjiuwen/core/foundation/tool/mcp/client/streamable_http_client.py#L500-L540) | 已规划审核 Lua 工具；外部工具有需求再经统一授权接入 MCP |
| 凭据与模型 | 模型目录、推理选项、账户与配置接口 | 模型客户端支持独立 OAuth 认证和模型目录，另有设置文件原子替换；不据此推断所有入口统一使用同一配置优先级 [模型客户端](../../../agent-core/openjiuwen/core/foundation/llm/model_clients/openai_account_model_client.py#L46-L96) · [配置写入](../../../agent-core/openjiuwen/core/foundation/llm/utils/provider_utils.py#L55-L125) | 首版只规划一个真实模型；需独立明确配置覆盖次序与凭据来源 |
| 高层工作流 | 计划更新、持续目标、代码审查、轮次差异 | Teams 有计划提示注入、任务目标及交付评估、评审角色构建；这些是团队机制，不等于对外提供 Codex 的对应接口 [计划](../../../agent-core/openjiuwen/agent_teams/rails/team_plan_mode_rail.py#L67-L109) · [目标](../../../agent-core/openjiuwen/agent_teams/rails/team_goal_rail.py#L58-L102) · [评审](../../../agent-core/openjiuwen/agent_teams/workflow/review.py#L58-L88) | 暂无此类功能；先将基本工具和委派的输入、结果与失败如实呈现 |

## 架构选型

| 选项 | 收益 | 代价与选择条件 |
|---|---|---|
| Python 宿主＋Lua 的独立实现（推荐） | Python 可以独立定义调用归属、故障恢复和可观测事件；Lua 插件不依赖另一个框架的运行时对象 | 需自行完成最小模型循环与插件桥接；若现有并发、取消、恢复三个验收面跑不通，先收缩设计，不增加插件种类 |
| 把 Agent Core 整体当作运行时 | 可复用现成 Python 智能体框架，适合目标转为尽快接入其既有能力 | 必须实测能否接管工具调度、取消、存储和 Lua worker 生命周期；不能同时让它和 DSH Lua 各自维护会话真源 |
| 只借鉴或适配窄组件 | 可复用模型接口、工具描述或交互事件设计，不要求共享核心状态 | 只在适配层不把框架对象、权限或持久化语义泄漏进宿主接口时采纳；先查依赖和许可证，再测实际删掉多少自有代码 |
| 首版复制 Codex 协议 | 可以围绕一个现成客户端协议规划 | 在第二客户端出现前只增加握手、订阅和版本维护成本；不做首版依赖 |

Agent Core 为 [Apache-2.0](../../../agent-core/LICENSE)，上游 DeepSeek Harness 为 [MIT](../../../deepseek-harness/LICENSE)。本轮仅对照设计和行为，没有引入源码；以后复制代码须单独核对其授权与适用的第三方声明。

## 建议的交付顺序

| 目标 | 当前规划 | 下一步建议与判断条件 |
|---|---|---|
| 共用基础 | 已定义项目事件、Lua 进程隔离、委派和 TUI；宿主生命周期和模型配置未定 | 先打通既有只读切片，另行设计启动就绪、停止接单、排空及退出顺序；明确配置来源、凭据注入、失败诊断；运行现有并发与恢复契约再评价架构 |
| 本地只读助手 | 有逐次鉴权和拒绝结算，不需要工作区写入 | 先补审批请求与调用绑定、超时、取消和审计；轮中引导仅在交互需要后单列，不依赖写入工具或独立 RPC 服务 |
| 本地编码助手 | 只读工具不能写出或验证代码变更 | 先设计受限补丁与差异预览，再接有界的沙箱命令和输出；审批必须绑定实际执行对象，派发前重验权限；PTY、持久终端和不限用途的执行不作为前置 |
| 多客户端产品 | 同进程 Python 接口足以服务本地 TUI | 有第二个真实客户端再抽取独立协议，先定义请求 ID、能力协商、游标恢复和撤销订阅，再选传输；不先复制 Codex 的方法名 |
| 扩展生态 | 已有审核 Lua 扩展与本地委派设计 | 先完成有限的插件清单与权限模型；出现外部工具需求再接 MCP，第三方插件开放以系统隔离验证为前提；不迁插件市场、账号生态或完整团队平台 |

这些是对照建议，不修改首版承诺或验收编号。首版的差异化目标由四个未执行的验收约束固定：[AC-TL-001 同插件真实重叠](../../tests/contracts/tools_contract.md)、[AC-SA-003 父子共用许可仍能推进](../../tests/contracts/subagents_contract.md)、[AC-PS-004 父子终态同事务、AC-PS-015 恢复幂等](../../tests/contracts/persistence_contract.md)。会话回退不会撤销外部副作用；上下文压缩也不能删除用于重放的已提交事实。

## 评审结论

| 评审项 | 判断 |
|---|---|
| 评分 | ⚡ 很扎实的是约束定义，不是已验证的产品能力 |
| 致命问题 | 不能把可恢复会话当成可回滚的工作区，也不能将 Lua worker 进程分离当作系统权限沙箱 |
| 怎样达到有品位 | 用一条假模型轨迹串起同插件并行、父子取消和持久重放；故障点用屏障控制，不以耗时猜测行为 |
| 改进方向 | 保留同进程 TUI；先闭合宿主启停和可观测性，再确定是否需要编码权限或外部协议 |
