# D-TM-003 启动时关闭团队模式

> slug：`disable-team-mode`

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 聊天页、CLI、TUI 和工作台没有专用开关。把 `defaultEnabled` 设为 false 关不掉已经写下 `team/mode=true` 的会话 |
| 业务/技术背景 | [D-TM-001](D-TM-001-team-task-dag.md) 规定无模式根默认开启，已存选择不被默认配置覆盖。装配文件可以改默认值，见 [D-UI-007](D-UI-007-shared-overlay-file.md)。调用方现在要一条启动旗帜，带上就把团队关掉 |
| 目标边界 | 四个入口增加 `--disable-team-mode`。带上后，无模式根不提供团队工具；已存 true 的根在准备步骤写成 false。不新增 `/team`，不改四个任务工具，不把开关做成页面控件 |

## 关联功能

[团队任务板](../features/team.md)、[命令行](../features/cli.md)、[本机聊天网页](../features/chat-web.md)、[终端界面](../features/tui.md)、[Agent工作台](../features/agent-workbench.md)

可观测结果只写在功能清单。本文不列 `F-*`。

## 架构设计

### 用法与接口

```sh
dsh-lua run --workspace "$PWD" --disable-team-mode -- '你好'
dsh-lua-web --workspace "$PWD" --disable-team-mode
dsh-lua-tui --workspace "$PWD" --disable-team-mode
dsh-lua-workbench --workspace "$PWD" --disable-team-mode
```

旗帜写成调用方覆盖：替换 `agent-team`，`defaultEnabled` 为 false，`forceDisabled` 为 true。工作台把同一旗帜转给 CLI，自己不嵌入后端。

### 核心思路

**启动旗帜比已存选择更强。** `defaultEnabled=false` 只挡住无模式根。`forceDisabled=true` 让准备步骤把仍开启的根写成关闭。省略旗帜时，已存选择仍按 D-TM-001。

```text
--disable-team-mode
  → 调用方覆盖 agent-team { defaultEnabled: false, forceDisabled: true }
  → 准备步骤
       无模式 → 不写开启，不挂团队工具
       已存 true → 追加 team/mode false，再准备时不挂工具
       已存 false → 不追加
省略旗帜
  → 仍走 D-TM-001
```

### 分层与组件

```text
CLI / 聊天页 / TUI / 工作台
  → 宿主 disable_team_overlay
  → ApplicationSpec.caller_overlay 或 CLI --disable-team-mode
  → Lua agent-team.forceDisabled
  → 根会话 team/mode
```

| 组件 | 职责 | 不负责 |
|---|---|---|
| 入口旗帜 | 收下开关，写入或转发覆盖 | 解释任务板 |
| 宿主覆盖函数 | 合并进已有 `agent-team` 替换 | 读写会话 |
| `agent-team` | `forceDisabled` 时关掉已开启的根 | 提供人用斜杠 |
| 工作台 | 把旗帜和额外目录转给 CLI | 另做权限或团队界面 |

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 专用旗帜 | 四个入口都叫 `--disable-team-mode` | 调用方不用手写装配文件 |
| 强制关闭 | `forceDisabled` 覆盖已存 true | 用户要求旧会话也关掉 |
| 与装配文件合并 | 已有 `agent-team` 替换时改它的配置，旗帜优先 | 同层重复替换会被 Loader 拒绝 |
| 历史入口 | TUI `--project` 带该旗帜时在打开界面前拒绝 | 只读历史不执行覆盖 |
| 工作台转发 | 启动命令原样交给 CLI | 工作台不另写一套团队规则 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 只把 `defaultEnabled` 设为 false | 已存 true 的会话仍开着 |
| 页面或斜杠 `/team` | D-TM-001 已拒绝人用模式开关 |
| 工作台自己打开 Application | 工作台只转发 CLI |
| 省略旗帜时改默认开启 | 未要求改变缺省行为 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 省略旗帜时，已存 true／false 仍不被 `defaultEnabled` 覆盖 |
| 不变量 | 关闭后旧任务快照仍可回放，四个任务工具名不变 |
| 约束 | 不新增 `/team`，不加 Python 业务兜底 |
| 边界条件 | 无模式根带旗帜时不写 `team/mode`，工具不出现 |
| 边界条件 | 已存 true 的根带旗帜续跑时追加一次 false |

## 变更记录

| 日期 | 修改原因 | 最终决策 |
|---|---|---|
| 2026-12-23 | 调用方要启动时关掉团队，含已存开启的会话 | 四入口增加 `--disable-team-mode`；`forceDisabled` 覆盖已存 true |
