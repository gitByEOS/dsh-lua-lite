# D-PM-004 可写档的额外目录

> slug 用简短英文 kebab-case 描述方案主题，文件名 `D-PM-004-extra-writable-dirs.md`

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | `workspace-write` 只能写一个工作区根。推送脚本要把产物写到工作区外的固定目录，只好改用完全访问 |
| 业务/技术背景 | 上游可写档的含义是工作区根、显式额外目录和平台临时区。额外目录由调用方点名，配置字段是数组 |
| 目标边界 | 工作区根仍只有一个。额外目录只加在 Bash 沙箱上。文件工具仍只走工作区相对路径。不做会话级临时授权，不改三档名字 |

## 关联功能

[权限](../features/permission.md)、[命令行](../features/cli.md)、[本机聊天网页](../features/chat-web.md)、[Agent工作台](../features/agent-workbench.md)

## 架构设计

### 用法与接口

```python
ApplicationSpec(
    workspace=workspace,
    permission_mode="workspace-write",
    extra_writable_dirs=(server_dir, cache_dir),
)
```

```sh
dsh-lua run --workspace "$PWD" --permission-mode workspace-write \
  --extra-writable-dir /abs/server --extra-writable-dir /abs/cache -- '推送'
dsh-lua-web --workspace "$PWD" --permission-mode workspace-write \
  --extra-writable-dir /abs/server
dsh-lua-workbench --workspace "$PWD" \
  --extra-writable-dir /abs/server
```

### 核心思路

**根还是一个，额外目录用数组点名。** `workspace-write` 的可写集合是这一个工作区根、数组里的额外目录、平台临时目录，以及链接工作区的仓库 `.git`。`read-only` 和 `danger-full-access` 不消费这份数组。数组省略时行为与现在相同。对外名字用 extra 和 dir，避免再出现第二个 root。

```text
workspace-write
  工作区根（一个）
  + extra_writable_dirs[]
  + 平台临时目录
  + 链接工作区的仓库 .git
read-only / danger-full-access
  不追加额外目录
```

### 分层与组件

```text
CLI / 聊天页 / 嵌入方
  → ApplicationSpec.extra_writable_dirs
  → 打开时校验并冻结
  → Sandbox 只在 workspace-write 写入 Seatbelt / bwrap
工作台
  → 启动时收下同一旗帜
  → 每次运行转给 CLI `--extra-writable-dir`
文件工具
  → 仍只接受工作区相对路径
```

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 单根 | `workspace` 仍是一个目录 | 项目库、文件工具和会话身份都绑在这个根上 |
| 数组 | `--extra-writable-dir` 可重复声明，打开后去重 | 调用方一次点名多处；旗帜和字段都叫 extra writable dir |
| 物理目录 | 必须是已存在的绝对目录，路径上不能有符号链接 | 授权的是调用方点名的那一处，不跟随链接扩权 |
| 档位消费 | 只有 `workspace-write` 把额外目录写进沙箱 | 只读档不能靠额外目录获得写权；完全访问本来就不限制 |
| 文件工具 | 不扩大有限路径模型 | 既有契约要求可写档不改变文件工具的工作区边界 |
| 失败即拒绝 | 缺失、非目录、符号链接或非法字符在打开前拒绝 | 静默丢掉一项会让调用方以为已经授权 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 用 `danger-full-access` 代替额外目录 | 会放开整机写权，超出推送所需目录 |
| 把服务器目录写成可写档特例 | 换一个项目就要改沙箱代码 |
| 会话运行中再 `registerWritableRoot` | 本地不加 grant 表；本切片只接受启动时点名 |
| 文件工具也写额外目录 | 会打破工作区 `dir_fd` 路径模型 |
| 额外目录跟随符号链接 | 链接可以指到未点名的目录 |
| 本切片改 TUI | TUI 任务进行中；工作台后来只转发 CLI，不另做权限界面 |
| 对外沿用 `additionalWritableRoots`／`--additional-writable-root` | `root` 和工作区根撞名，命令行也不像调用方用语 |
| 同时保留新旧旗帜 | 兼容别名会留下两套公开名字 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 工作区根始终只有一个 |
| 不变量 | `read-only` 的启动参数没有额外目录写授权 |
| 不变量 | 额外目录路径用参数名进入 Seatbelt，不写进策略正文 |
| 约束 | 数组元素必须是已存在的物理绝对目录 |
| 约束 | 有限文件工具的路径模型不变 |
| 边界条件 | 省略数组时，可写档仍只写工作区、临时目录和链接仓库的 `.git` |

## 变更记录

| 日期 | 修改原因 | 最终决策 |
|---|---|---|
| 2026-12-22 | 对齐上游可写档的额外目录 | 单根加数组；只扩 Bash 沙箱；启动时点名 |
| 2026-12-22 | 公开名字与单根冲突 | 旗帜改为 `--extra-writable-dir`，字段改为 `extra_writable_dirs`，不留旧名 |
| 2026-12-23 | 工作台要把额外目录交给 CLI | 工作台启动收下 `--extra-writable-dir` 并转发给每次 `dsh-lua run` |
