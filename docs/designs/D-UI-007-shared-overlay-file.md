# D-UI-007 同一份装配文件

> slug：`shared-overlay-file`

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 执行模式的 TUI 还不能读 CLI `run` 已经在用的那份显式装配文件，团队是否开启就无法跟 CLI 走同一条路 |
| 业务/技术背景 | 读取规则已经在 CLI 的装配文件里。待办、目标、团队任务板都是现成 Lua 插件。TUI 只接同一份 `Application`。`/tasks` 的含义见 [D-TM-001](D-TM-001-team-task-dag.md)，主屏幕回滚见 [D-UI-006](D-UI-006-print-scrollback.md) |
| 目标边界 | TUI 执行模式增加与 `dsh-lua run` 相同的 `--config`。只读历史不吃这个参数。不新增斜杠，不改三个插件，不增加只给测试用的产品入口 |

## 关联功能

[终端界面](../features/tui.md)

可观测结果只写在功能清单。本文不列 `F-UI-*`。

## 架构设计

### 用法与接口

```python
# 两个入口调用同一个宿主读取函数，谁也不导入谁的渠道包
assembly = read_configuration(path)  # 省略路径时得到空字典
# 非法文件：ApplicationError("invalid_cli_config")，此时应用尚未打开
spec = ApplicationSpec(..., **assembly)
```

文件顶层仍然只有`user_overlay`与`caller_overlay`。团队默认已开启；显式改变默认值仍通过caller_overlay替换已有agent-team条目并设置defaultEnabled，不增加新顶层字段。`defaultEnabled` 的生效范围仍由 [D-TM-001](D-TM-001-team-task-dag.md) 规定，TUI 不解释它。

### 核心思路

**装配文件只有一个读取器，TUI 不另写一套 JSON 规则。** 读取器今天放在 CLI 渠道包里。TUI 若去导入那个包，两个入口就互相牵上了。所以把读取器挪到宿主里，与图片读取一类的平台原语放在一起。CLI 改为调用挪走后的函数，不留一层转调。

拒绝发生在打开模型选择、打开历史界面、写入 `DSH_LUA_HOME` 之前，也发生在「必须是交互终端」这道门之前。否则非法文件会先被终端门槛挡住，用户看不到与 CLI 相同的拒绝。TUI 不因此取消自己打开界面时的终端要求，也不复制 CLI 的 JSONL 结果帧。

### 分层与组件

```text
--config 路径
  → 宿主读取器（普通文件、字节上限、仅两份覆盖列表）
       ├─ 失败 → invalid_cli_config，沿用 CLI 已有诊断与退出码，应用未打开
       └─ 成功 → ApplicationSpec 的 user_overlay / caller_overlay
                 调用方层末尾再接上 TUI 既有的 --approval-tool 那一条 replace
  → 现有 Lua Loader
  → 现有 todo / goal / agent-team 插件
已提交工具结果 → 现有公开投影 → 主屏幕回滚
/tasks → 仍只读本进程 Job
```

| 组件 | 责任 |
|---|---|
| 宿主读取器 | 判定文件能不能读、形状是不是两份覆盖列表 |
| TUI 参数 | 执行模式收下 `--config`；与 `--project` 同时出现时在打开界面前拒绝 |
| 既有 `--approval-tool` | 仍是调用方层里替换 `permission-policy` 的那一条，接在文件列表后面 |
| Lua Loader | 继续按用户层、调用方层装配；同一层同一条目重复操作仍由它拒绝 |
| 主屏幕 | 工具回执只走已有投影，不新开面板 |
| CLI `history` / `export` | 继续只读同一个 `DSH_LUA_HOME`，不加载这份文件 |

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 一个读取器 | 字节上限、普通文件、非阻塞打开、重复键、数值与深度、顶层仅两个列表，都留在这一处 | 复制一份到 TUI 后，两边的拒绝会慢慢分叉 |
| 读取器的位置 | 放在宿主，不放在任一渠道包 | 渠道包互不导入。从 TUI 导入 CLI 包会把 CLI 入口一起拉起来 |
| 失败先于界面 | 非法文件与「历史入口带了 `--config`」都在终端门槛和打开应用之前结束 | 交互终端那句提示不能盖住装配失败。只读历史也不该先画出界面再解释 |
| 历史不装载 | `--project` 不接收这份文件，拒绝也不使用 `invalid_cli_config` | CLI 的 `history` 与 `export` 本来就没有 `--config`。只读 profile 不该吃执行模式的覆盖 |
| 不自动发现 | 只读参数指到的那个路径，不扫工作区 | 与 CLI `run` 相同。工作区里放一份文件不能变成隐式配置 |
| 覆盖怎么并 | 文件里的两份列表原样进入 `ApplicationSpec`。已有的审批工具替换接在 `caller_overlay` 末尾 | 规格只有一个调用方列表。文件在前，才是用户写下来的那一份；审批旗标是 TUI 原来就有的一条 |
| 同条目冲突 | 文件和 `--approval-tool` 都替换同一条目时，交给 Loader 已有的同层重复拒绝 | 在 TUI 里把两份 `permission-policy` 合成一份，会变成第三套策略 |
| 团队开关 | 只通过上述 `caller_overlay` 写入 `agent-team` | [D-TM-001](D-TM-001-team-task-dag.md) 已拒绝 `/team`，也拒绝把开关塞进任务更新 |
| 回执落点 | 规划工具的完成结果按已有工具投影进入主屏幕回滚 | 三个插件不改。`task-<n>` 可以出现在工具回执里，因为它是任务板自己的标识 |
| `/tasks` | 仍是本进程后台 Job 的列表 | 任务回执和后台命令不是同一列表。把 `task-<n>` 写进 `/tasks` 会把两边混掉 |
| 联合读取 | TUI 写入会话，CLI 的 `history show` 用同一个 `DSH_LUA_HOME` 只读 | 两个入口已经各自解析这个目录。不新增传递会话的产品命令，也不让一个渠道导入另一个 |
| 验收位置 | 安装好的 `dsh-lua-tui`，真实 PTY，假模型，放在 `tests/e2e` | 屏幕回执要看安装入口的主屏幕。这条路径不进 `pyproject.toml` 的 `testpaths`，也不进常规门禁 |
| 驱动器 | 目标轮次驱动器保持原样 | 假模型若收到它排入的后续轮，用结束文本接住即可。不为了让测试停下来而关掉驱动器或加开关 |

底带、滚轮和右键的归属仍以 [D-UI-006](D-UI-006-print-scrollback.md) 为准。本文不把滚轮、拖选、右键写进通过条件。

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| TUI 导入 CLI 渠道包来调用现有读取函数 | 导入渠道包会执行 CLI 入口。两个入口就此耦合，也破坏现有的导入隔离 |
| 在 TUI 里再写一个 JSON 读取器 | 同一份文件会出现两套拒绝 |
| 为了诊断一致，让 TUI 打出 CLI 的 JSONL 结果帧 | TUI 没有这条输出通道。一致的是失败码、诊断和退出码 |
| 工作区自动发现装配文件 | CLI `run` 只认显式路径。自动发现会让目录里的文件悄悄改变工具 |
| 把 `--config` 装进只读 `--project` | 历史 profile 不执行这套覆盖。CLI 的 history／export 也不读该文件 |
| 新增 `/team`，或给 `team_task_update` 加模式参数 | [D-TM-001](D-TM-001-team-task-dag.md) 已经拒绝。开关只放在根上的`team/mode`；无已存选择时`defaultEnabled`缺省true，显式false可关闭，已有选择不覆盖 |
| 把团队任务放进 `/tasks`，或把 `job_id` 显示成 `task-<n>` | `/tasks` 已是本进程 Job。混列表之后无法分辨后台命令和任务快照 |
| 重写 todo、goal、team 插件来生成 TUI 专用回执 | 回执已经有公开投影。改插件会把屏幕需求写进业务 |
| 增加只给测试用的产品入口、环境开关或调试命令 | 验收必须走安装好的 `dsh-lua-tui` 与 `dsh-lua` |
| 把这条 e2e 放进 `testpaths` 或常规门禁 | 它依赖真实 PTY 和安装入口，成本与集成门禁不同 |
| 用这次 e2e 宣布滚轮、拖选、右键已验 | 这三件事仍是人工未验，通过条件不能把它们算进去 |
| 在 TUI 里合并两份同一条目的替换 | 合并规则会变成新的策略语言。重复条目继续由 Loader 拒绝 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 执行模式与 CLI `run` 读取同一形状的文件：只有 `user_overlay` 与 `caller_overlay` |
| 不变量 | 非法文件的失败码是 `invalid_cli_config`，诊断与退出码沿用 CLI，应用与会话都还没打开，模型零请求 |
| 不变量 | 省略 `--config` 时不读取工作区。`--project` 不装载该文件 |
| 不变量 | TUI 渠道包与 CLI 渠道包互不导入 |
| 不变量 | `/tasks` 仍只列出本进程后台 Job，不出现 `task-<n>` |
| 不变量 | 工具名仍是 `todo_write`、`create_goal`、`get_goal`、`team_task_create`、`team_task_get`、`team_task_list`、`team_task_update` |
| 约束 | 不改三个插件，不加 Python 业务兜底，不加只给测试用的产品入口 |
| 约束 | `tests/e2e` 不写入 `pyproject.toml` 的 `testpaths`，不进常规门禁。跑安装版 `dsh-lua-tui`，真实 PTY，假模型 |
| 约束 | 滚轮、拖选、右键不进入这次验收的通过条件 |
| 边界条件 | 文件与 `--approval-tool` 替换同一条目时，按 Loader 已有冲突拒绝，不合成一份新策略 |
| 边界条件 | 目标驱动器可能再排一轮。测试接住它，产品不为此增加开关 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-12-03 | 未完成 | 只记录取舍。未改实现，未跑验收 |
