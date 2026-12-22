# 权限

## 概述

| 字段 | 说明 |
|---|---|
| 业务目标 | 调用方能区分读、工作区写入和离开隔离，也能把沙箱档与审批策略捆成预设 |
| 边界 | 判定在权限服务。Shell、文件工具和子代理只消费结果。不实现 Auto review |
| 关键概念 | 沙箱档、审批策略、预设 |

## 功能清单

| 状态 | F 编号 | 可观测结果（主体在触发条件下产生） | design |
|---|---|---|---|
| ✓ | F-PM-001 | 真实Bash在read-only不能路径写。未给出额外目录时，workspace-write仅根内路径写。只有danger-full-access原样启动可写根外；缺强制隔离能力时受限命令前置拒绝，不降级 | D-PM-001 |
| ✓ | F-PM-002 | 预设与显式双值等价，执行不读预设名；ask仅对待审请求询问，never自动拒绝待审；非法名、冲突配置或审批拒绝不启动用户命令、不发job_id | D-PM-001 |
| ✓ | F-PM-003 | CLI与新会话省略权限时为read-only＋ask；审批allow不扩大硬上限，新full宿主也不升级旧只读／可写子 | D-PM-001 |
| ✓ | F-PM-004 | `workspace-write` 对链接工作区额外允许写它的仓库 `.git`。`read-only` 不追加。符号链接和普通仓库目录不追加 | D-PM-002 |
| ✓ | F-PM-005 | `workspace-write` 可以在系统临时目录新建文件，`read-only` 不能。macOS 同时包括 `/tmp` 的实路径和每用户临时目录。Linux 的 bwrap 只在容器内挂一块 `/tmp`，不绑定宿主临时目录 | D-PM-003 |
| ✓ | F-PM-006 | 调用方给出额外可写目录数组后，`workspace-write` 的 Bash 能在这些目录新建文件，未点名的根外目录仍不能写。`read-only` 即使带了这份数组也不能写。缺失、非目录或符号链接在打开前拒绝。工作区根仍只有一个 | D-PM-004 |

### 公开配置与边界

| 配置／条件 | 可观察结果 |
|---|---|
| 省略配置 | permission_mode=read-only、approval_policy=ask |
| permission_preset=workspace-write | 与显式workspace-write＋ask相同 |
| permission_preset=danger-full-access | 与显式danger-full-access＋never相同 |
| 预设冲突或非法值 | preset与任一显式双值同时提供、未知名、auto／custom或非法枚举均在用户执行资源创建前拒绝 |
| ask／never | ask仅对待审请求询问；never自动拒绝待审而非自动允许；CLI与子代理没有可用人工答复时拒绝 |
| 三态路径写 | read-only拒绝文件路径写（必要/dev/null输出除外），workspace-write允许根内写并允许平台临时目录；给出额外目录数组后这些目录也可写，仍拒绝其余根外路径。full不加文件效果限制 |
| extra_writable_dirs | 省略时为空。只在 workspace-write 生效。元素必须是已存在的物理绝对目录 |
| 进程执行档 | 活full进程不能被后续低档请求复用；新进程不保留旧Shell环境 |

文件工具原路径行为由[工具清单](tools.md)维护，不代替Bash隔离。子权限由[子代理清单](subagents.md)维护；创建不得超父，旧目标不因新full宿主升级，旧full目标在低档新宿主执行拒绝但历史与descriptor不改。三态只描述文件效果，根外读取、网络和外部代理副作用不在承诺内；Linux强制执行仍需实机验收。

## 阻塞延后

| 功能或依赖 | 阻塞原因 | 解除条件 |
|---|---|---|
| Auto review、`auto`／`custom` 预设 | 不在 TASK-016 | 另立设计 |

## 明确不做

| 排除事项 | 排除原因 |
|---|---|
| 尚无离开隔离的启动时接受 `danger-full-access` | 与 `workspace-write` 没有可观察差异 |
| 由 Shell 或任务注册表解释预设 | 会把权限判定写进生产方 |
