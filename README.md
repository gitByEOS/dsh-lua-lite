# DSH Lua

DeepSeek Harness 的 Lua 移植版：保留 Cordis 的插件装配语义，用 Lua 5.4 替代 JS／TS 插件层，Python 只负责嵌入与平台原语。项目先交付可定制后端，再交付独立渠道。目前只有规划，没有可运行程序。

## 核心诉求

[四项核心诉求与验收边界](docs/core-requirements.md)独立维护。优先级：Lua Cordis 与上游同步 → 可嵌入后端 → Cursor 式会话结构 → 独立 TUI／CLI。

## 首版门槛

由 Lua 插件提供轮次、模型、工具、权限、会话与委派，移除必需提供方时拒绝启动。首版保持本地子代理、同批工具并行、同一 Lua 插件的独立调用可重叠，以及指定轮次及其后代取消。发布 CLI 支持流式验收；后端不依赖 CLI 或 TUI，但必须运行 Lua。上游变更按[移植映射](docs/upstream/dsh-port-map.md)对账，未移植或有意不同的行为明确记录。

## 目录

```text
lua/
  cordis/           Context、Fiber、服务、事件与 Loader
  bridge/           模块环境、协程挂起与结构化值
  plugins/          轮次、模型、工具、权限、会话、存储与子代理
  bundles/          可复用的插件条目组合
  profiles/         后端装配入口，渠道复用同一组合
src/dsh_lua/
  api/              公开输入、结果和事件类型
  application/      Python 嵌入接口与 Lua 应用实例管理
  host/             异步 I/O、事务、凭据、许可执行与 worker
  bootstrap/        启动 Lua、加载指定 profile
  channels/
    cli/            独立命令入口、文本流与 JSONL 编码
    tui/            独立终端入口、控制器、视图模型与渲染
docs/
  upstream/         移植映射与上游同步记录
  designs/          设计取舍（D）
  features/         可观测功能清单（F）
tests/
  contracts/        验收映射（AC）
  integration/      发布 CLI 进程、嵌入、插件语义与持久化验收
```

## 文档索引

| 模块 | 设计 | 功能 | 验收 |
|---|---|---|---|
| Lua Cordis 与上游同步 | [D-PL-001](docs/designs/D-PL-001-lua-cordis-parity.md) | [插件移植](docs/features/plugins.md) | [插件契约](tests/contracts/plugins_contract.md) |
| 应用接口 | [D-AP-001](docs/designs/D-AP-001-embeddable-application.md) | [嵌入与定制](docs/features/application.md) | [应用契约](tests/contracts/application_contract.md) |
| 命令行 | [D-CL-001](docs/designs/D-CL-001-standalone-streaming-cli.md) | [命令行](docs/features/cli.md) | [CLI 契约](tests/contracts/cli_contract.md) |
| 运行时 | [D-RT-001](docs/designs/D-RT-001-host-and-lua.md) | [运行时](docs/features/runtime.md) | [运行时契约](tests/contracts/runtime_contract.md) |
| 持久化 | [D-PS-001](docs/designs/D-PS-001-project-storage.md) | [持久化](docs/features/persistence.md) | [持久化契约](tests/contracts/persistence_contract.md) |
| 并行工具 | [D-TL-001](docs/designs/D-TL-001-parallel-tools.md) | [并行工具](docs/features/tools.md) | [工具契约](tests/contracts/tools_contract.md) |
| 子代理 | [D-SA-001](docs/designs/D-SA-001-local-delegation.md) | [子代理](docs/features/subagents.md) | [子代理契约](tests/contracts/subagents_contract.md) |
| 终端界面 | [D-UI-001](docs/designs/D-UI-001-event-driven-tui.md) | [终端界面](docs/features/tui.md) | [终端界面契约](tests/contracts/tui_contract.md) |

## 交付顺序

```text
Lua Cordis 语义与上游对照 → Lua 后端切片与 Python 嵌入 → 项目会话存储插件 → 独立 CLI／TUI
                                   └→ 早接 CLI 薄壳验收流、并行、委派和取消
```

后端阶段用临时存储插件验证替换性；首版发布仍须通过项目存储契约。`channels/cli` 与 `channels/tui` 互不调用。CLI 的文本流与版本化 JSONL 作为集成验收入口；TUI 只管理终端视图模型。外部项目直接嵌入后端，不启动渠道或 App Server。上游会话不在此处写入或转换。

## 验收方式

先核对 D → F → AC 的引用，再运行下方锚点检查。检查须报告实际匹配的 AC 数；跳过校验不算通过。通过后才运行契约列出的 pytest 节点。

```sh
bash "$HOME/.claude/skills/feat-verify/scripts/feat_check.sh" .
```

当前只有规划，所有 F 标 `×`；验收缺少测试锚点，不进入功能测试。不能以空测试或跳过测试替代证据。
