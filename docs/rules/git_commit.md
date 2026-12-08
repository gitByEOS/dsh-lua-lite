# 代理提交

提交说明格式：`<new|mod|del>: [<范围>] <说明>`

| 动作 | 含义 |
|---|---|
| `new` | 新增 |
| `mod` | 修改 |
| `del` | 删除 |

| 范围 | 内容 |
|---|---|
| `lua` | Lua 插件与业务（不含擅自改 `lua/cordis/`） |
| `host` | Python 嵌入、宿主原语与 worker |
| `cli` | 独立 CLI 渠道 |
| `tui` | 独立 TUI 渠道 |
| `aw` | 本机 Agent 工作台渠道 |
| `docs` | README、设计、功能、契约、任务队列 |
| `rules` | `AGENTS.md` 与 `docs/rules/` |

一次提交只写一个范围，说明用中文，写清变更目的。同一功能的实现、测试和必要文档作为一个整体提交；无关功能、规则和其他任务的草稿分批。跨目录时以产品范围（`lua` / `host` / `cli` / `tui`）为准，不要为测试或契约另拆 `docs` 提交。

例：`mod: [lua] 同批只读并行上限对齐为可配 10`

## 提交前检查

- 按 [AGENTS.md](../../AGENTS.md) 完成对应范围的测试与验收；发布前全量 `feat-verify check` 必须通过
- 执行 `git log -10 --format='%s'; git status --short`，确认近期提交语言、风格及工作区状态
- 执行 `git diff --check`，审查变更与暂存内容
- 不提交凭据、本地配置、缓存、临时产物、`.claude/` 和其他任务的草稿
- 仅在用户明确要求时提交；禁止在未授权时推送
- 上游 `../deepseek-harness` 只读，不纳入本仓库提交
