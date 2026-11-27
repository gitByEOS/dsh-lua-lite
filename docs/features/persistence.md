# 持久化

## 概述

| 字段 | 说明 |
|---|---|
| 业务目标 | 按工作区隔离历史，支持根子会话查询、恢复、重放和导出 |
| 边界 | 本地项目、会话和附件；不读写 Cursor 或上游 DSH 的存储 |
| 关键概念 | 项目绑定、提交水位、会话序号、附件摘要、导出快照 |

## 功能清单

| 状态 | F 编号 | 可观测结果（主体在触发条件下产生） | design |
|---|---|---|---|
| × | F-PS-001 | 用户从同一工作区的路径别名打开项目时看到同一份历史；打开其他工作区时不会看到该历史 | D-PS-001 |
| × | F-PS-002 | 项目已有写入者时，第二个宿主申请写入会收到项目占用错误 | D-PS-001 |
| × | F-PS-004 | 从保存的游标重新跟随会话或父子树时，读者按顺序收到之后的已提交事件，不漏不重 | D-PS-001 |
| × | F-PS-005 | 用户可以读取会话引用的完整附件；无法发布的附件不进入历史，已引用附件损坏时读取报错 | D-PS-001 |
| × | F-PS-006 | 用户显式导出时得到同一时点的根、子会话及引用附件；发布中断不会暴露半成品 | D-PS-001 |
| × | F-PS-007 | 用户重放历史时，可以重建已提交的模型输入快照，不重新执行模型、工具或插件 | D-PS-001 |
| × | F-PS-008 | 宿主恢复同一次中断后，再次重开不会重复写入结算 | D-PS-001 |
| × | F-PS-009 | 子activation终态与对应父完成通知／待投递事实原子可见，子终态在前，原启动回执不改变 | D-PS-001 |

### 退役功能

| 状态 | F 编号 | 原可观测结果 | 退役原因与替代 |
|---|---|---|---|
| ×（退役） | F-PS-003 | 读取父子历史时，子轮次终态与对应的父委派结果同时可见，且子终态排在前面 | 异步协议原工具结果为早期启动回执，不能再与子终态同事务；由F-PS-009替代 |

以上全部为TASK-011规划，未实现，不在TASK-010中用内存事件冒充事务验收。

## DSH 对照

- [@deepseek-ai/dsh-session-persistence-sqlite](../../../deepseek-harness/packages/session/session-persistence-sqlite/package.json)：参考 SQLite 会话持久化
- [@deepseek-ai/dsh-session-persistence-jsonl](../../../deepseek-harness/packages/session/session-persistence-jsonl/package.json)：参考 JSONL 会话记录，不承诺格式兼容
- [@deepseek-ai/dsh-session-projection](../../../deepseek-harness/packages/session/session-projection/package.json)：参考从事件构建会话视图
- [@deepseek-ai/dsh-attachment-local](../../../deepseek-harness/packages/attachment/attachment-local/package.json)：参考本地附件存储

## 阻塞延后

| 功能或依赖 | 阻塞原因 | 解除条件 |
|---|---|---|
| 项目备份与还原 | JSONL 导出不包含数据库还原约定 | 单独验收活跃库一致快照与附件恢复 |
| 附件回收 | 尚无已提交引用、备份和保留期的共同规则 | 定义保留范围并验收并发回收 |
| 工作区搬迁、跨机同步及 Cursor／上游会话导入 | 涉及显式重新绑定或外部数据兼容 | 分别定义迁移格式、失败边界和验收 |

## 明确不做

| 排除事项 | 排除原因 |
|---|---|
| 从 JSONL 写回会话库 | JSONL 只供查阅和交换，不是运行时历史 |
| 按 Cursor 目录预建终端、MCP、画布状态 | 首版没有消费这些目录的功能 |
