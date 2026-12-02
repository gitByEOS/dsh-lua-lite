# D-SA-003 子代理模型指定透传（最小骨架）

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 与上游 DSH `tool-subagent` 对齐，让模型可为子委派显式指定 `provider`/`model`/`reasoning_effort` |
| 技术背景 | 本地仅 `model_transport`（OpenAI Responses SSE），无多 provider 路由；子代理与父共享网关 |
| 目标边界 | 参数校验与透传至 `turn.model_open` 请求面；**暂不路由**，网关仍用父应用已配置的 model/effort |

## 关联功能

[子代理](../features/subagents.md)

## 架构设计

### 核心思路

**先贯通接口与校验，再引入路由。** 与上游 `requestedAgentOptions` 对齐：`provider` 与 `model` 必须成对；`reasoning_effort` 依赖前两者；三者全省略则沿用父侧默认（不在请求中附加字段）。Python `model_http` 接收可选字段并记录，不改变 `_responses_request` 的实际 model 参数。

### 数据流

```text
subagent 工具调用
  → subagent:start 校验并写入 child_start 载荷
  → agent_loop:start 写入 turn 字段
  → request_model 合并进 model input
  → llm → turn.model_open → model_transport（记录透传，路由忽略）
```

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| `model_selection` 配置 | `tool-subagent` 插件开关 | 与上游默认 `false` 一致；关闭时不暴露 schema 字段 |
| 校验位置 | Lua `subagent:start` | 业务在插件层；与既有 `invalid_subagent_arguments` 一致 |
| 路由延后 | `model_http` 不切换 model | 避免半套多 provider；为后续白名单与真实路由留口子 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 首版即 Host 白名单路由 | 本地尚无 `allowedRoutes` 与 `list_subagent_models` 产品面 |
| Python 业务层校验透传字段 | 违反 Lua 业务 / Python 原语边界 |
| SQLite 持久化子模型路由 | 本次不改表结构；路由未生效时无用户可感知收益 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 未指定三字段时子模型行为与改前一致 |
| 约束 | 不改 `cordis/`、不改 SQLite；上游仓库只读对照 |
| 边界 | 透传字段进入子 turn 的 model 请求字典，不改变父 turn |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-12-02 | 通过（最小骨架） | 路由与白名单留后续任务 |