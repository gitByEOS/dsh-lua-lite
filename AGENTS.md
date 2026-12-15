# 项目维护指南

## 文档职责与更新时点

| 文档 | 面向谁／写什么 | 何时更新 |
|---|---|---|
| `AGENTS.md` | 维护者与编码代理：协作、验证、记录和交付规则 | 项目结构、维护规则、验证方式或交付流程变化时 |
| [README.md](README.md) | 外部开发者：项目定位、安装、最短可运行示例和文档入口 | 安装方式、公开入口或入门流程变化时 |
| [docs/designs/index.md](docs/designs/index.md) | 人类读者：设计目录，以及从 README 移出的边界与交付水位 | 设计集合变化，或公开入口与设计文档的分工变化时 |
| [docs/task.md](docs/task.md) | 维护者：任务队列、当前状态和完成证据；唯一任务状态源 | 领取、阻塞、完成或重开时改队列；一次只领取一项 |
| [docs/task_progress.md](docs/task_progress.md) | 执行代理：当前任务的中途交接与派发说明 | 换会话或把进行中任务交给另一代理时覆盖写入；完成后清空。不写第二份队列 |
| `CHANGELOG.md` | 发布使用者：按版本归纳用户可感知的变化、破坏性变更和迁移要求 | 准备版本发布时新增或更新；任务记录是素材，不直接复制 |
| [docs/core-requirements.md](docs/core-requirements.md) | 维护者：核心诉求、优先级与验收边界 | 用户确认调整项目目标或交付范围时 |
| [docs/capability-seams.md](docs/capability-seams.md) | 集成者与维护者：当前已实现的服务、提供方、消费者及支持边界 | 服务注册、注入、装配或公开入口变化后；按源码与真实入口核对，规划能力不画进已支持链路 |
| [docs/upstream/dsh-port-map.md](docs/upstream/dsh-port-map.md) | 移植维护者：上游包、条目和本地能力的映射、差异与证据 | 核对上游新增、变更或移除时；审计水位与发布水位分别记录 |
| [docs/rules/git_commit.md](docs/rules/git_commit.md) | 执行代理：提交格式、范围和分批 | 确定提交说明、范围或分批时；仅在用户明确要求时提交 |
| [docs/rules/aw-rsi.md](docs/rules/aw-rsi.md) | 执行代理：任务从工作台进入；做不到的能力记在此处并维护 rsi 进度 | 工作台入口、端口或能力边界变化时；发现工作台做不到某步时追加记录 |

本文件不重复入门教程、业务实现细节或任务清单。计划写入 `.claude/plan.md`，不在其中维护第二份任务状态。

## Python工具链

- uv管理Python环境和依赖；按[README](README.md#本地安装与运行)执行`uv sync --extra tui`并激活`.venv`，之后直接使用`python`、`dsh-lua`和`dsh-lua-tui`
- 日常使用默认开发安装，源码变化不用反复装包，依赖变化再同步；`pyproject.toml`与`uv.lock`保持唯一依赖来源，浏览器E2E额外同步`--group e2e`
- 产品验收才按[独立安装包流程](README.md#独立安装包验收)构建并安装非可编辑wheel，激活验收环境后直接`python -m pytest ...`；不以开发环境替代、不在验收环境同步源码项目
- Lua5.4、bash门禁和上游Node工具保留各自原生命令；Python代码里的`sys.executable`用于同解释器子进程，不替换成uv子进程
- 历史执行记录的原命令与解释器路径不改写；更新的是现行操作指南，不伪造旧证据

## Agent工作入口

- 任务的调查、复现和续跑一律走[工作台](docs/features/agent-workbench.md)。仓库可编辑安装启动：`dsh-lua-workbench --workspace "$PWD" --port 4117`，页面 `http://127.0.0.1:4117/`。不用旧验收目录里的进程
- 工作台做不到的步骤写入[aw-rsi](docs/rules/aw-rsi.md)，维护该条 rsi 进度，再从 4117 复验。不把单测或静态日志算作工作台已经跑过
- 工作台通过固定的已安装CLI运行任务，不另建Agent业务循环；CLI、TUI和嵌入验收仍从各自真实入口执行，底层单测不强制经过浏览器
- 浏览器前台验收先读页面状态再操作，关键写入后验证；完成后按用户要求保留页面，报告真实模型／回环模型、安装版本与未测范围，不把静态回放冒充真实执行

## 变更与验收

1. 一次只执行一个任务。先查看 [task.md](docs/task.md) 与工作区差异，保护未完成草稿；流转前按路径隔离产物，避免批量暂存夹带其他任务。执行代理不得改任务队列、不得暂存、提交或推送；不通过就留在「进行中」。未经授权不提交、不推送；上游 `../deepseek-harness` 只读。
2. 任务中途换会话，或把进行中任务派给另一代理时，覆盖写入 [task_progress.md](docs/task_progress.md)：当前任务、目标、已做、未做、工作区、不要动。过程草稿不进 `task.md`，也不进 `.claude/plan.md`。被接走或任务结束后清空该文件各节。
3. 按 `设计 D → 功能 F → 验收 AC → 测试` 维护引用：`docs/designs/` 写取舍和不变量，`docs/features/` 写用户可观测结果，`tests/contracts/` 写测试位置、方法与证据。行为变化先更新设计与契约；旧编号不复用，不为消除失联而删除。
4. 实现单测、任务切片验收和首版全量验收分开记录。单项任务可跑其内部单测；尚未具备测试锚点的产品验收不执行、不标通过。Lua 语义用 Lua 5.4 验证；嵌入、CLI 与 TUI 用本地构建并安装的 wheel 验证，不用 `src/` 代替安装包，不用进程内迭代代替真实 CLI 管道或真实终端里的 `dsh-lua-tui`。产品验收先检查锚点并记录匹配数；缺失、跳过或阻塞都不算通过。发布前全量 `feat-verify check` 必须通过。双端对照必须来自实际发布入口，静态轨迹不能放行。不增加仅供测试的产品入口。
5. 保持[核心边界](docs/core-requirements.md)：Lua 插件提供业务，Python 只负责嵌入及平台原语；CLI、TUI 共用后端但互不调用。不加 Python 业务兜底或 App Server。`lua/cordis/` 不是扩展点。
6. 提交格式、范围和分批见[代理提交](docs/rules/git_commit.md)。执行代理仍不得擅自暂存或提交。
