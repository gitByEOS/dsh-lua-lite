# Codex App Server 对照基线

> 历史调研：本记录不作为现行架构依据；以[四项核心诉求](../core-requirements.md)为准。

对照对象是 [Codex App Server 中文文档](https://www.bx9y.com.cn/wiki/openai_cn/codex/app-server.html) 与 [Codex 官方协议源码](https://github.com/openai/codex/blob/a0d5b0a661db3b34cd87bdf1c93736b90fd3694b/codex-rs/app-server-protocol/src/protocol/common.rs)（固定提交 `a0d5b0a`）。本地列以 [dsh-lua 规划](../../README.md#文档索引) 为准，不表示已经实现。本记录比较用户可用能力，不要求兼容 Codex 协议或复制全部模块；未验证 Codex 运行时行为。

| 模块 | dsh-lua 已规划 | Codex 对照与本地差距 |
|---|---|---|
| 客户端协议 | 同进程 TUI；按游标读取历史、跟随提交和显示实时预览 | `initialize` / `initialized`、连接级事件订阅及 `thread/unsubscribe`；本地未定义独立客户端握手、连接和订阅生命周期 |
| 会话管理 | 按项目存储、列表、读取、恢复、重放与导出 | 分叉、回退、归档、改名和 `thread/compact/start`；译文的 `thread/rollback` 已被移除，固定版本改用 [`thread/revert`](https://github.com/openai/codex/blob/a0d5b0a661db3b34cd87bdf1c93736b90fd3694b/codex-rs/app-server/README.md#L618-L627)；回退会话不等于还原文件 |
| 轮次与宿主 | 轮次启动、取消、增量显示；子代理先于根轮次终止 | `turn/steer` 可追加输入到活跃轮次；本地亦未定义宿主就绪、停止接单、排空写入和退出的契约，轮次取消不能代替宿主停机 |
| 文件与终端 | 宿主控制的工作区文本读取 | `fs/*` 文件写入与监听、补丁执行、沙箱 `command/exec` 及交互式 PTY；`process/spawn` 是实验接口，并非首版对标目标 |
| 权限与交互 | 逐次能力校验、委派不扩权、TUI 回答审批 | 命令与文件变更审批、通用问答 `item/tool/requestUserInput`；本地未定义许可范围、有效期、策略优先级和审计契约 |
| 扩展 | 审核过的 Lua 插件、本地委派与同批工具并行 | `skills/list`、MCP 服务和工具发现、插件安装管理；`thread/start.dynamicTools` 注册入口标为实验性，实际回调走 `item/tool/call` |
| 配置与模型 | 规划接入单一真实模型；凭据不交给 Lua 或重放 | `model/list`、分层配置读取和写入；本地未定义凭据来源、覆盖规则和模型选择接口 |
| 工作流 | 基础对话、工具及委派 | `turn/plan/updated`、`thread/goal/*`、`review/start`、`turn/diff/updated`；计划、持续目标、审查和轮次差异不是现有功能 |
| 账号与诊断 | 不在现有规划范围 | 账号登录、额度、`thread/tokenUsage/updated`、`feedback/upload`；其中账号生态依赖各自供应商，不应绑定本地内核 |

## 既有判断

此前对话提出了沙箱执行、补丁审批和轮中引导三个候选优先项。它们不是已批准的首版需求；优先顺序需结合本地只读助手与编码助手两种目标分别判断。用户可见的持久回放不等同于全量内部追踪，也不证明外部操作已执行。
