# 运行时

## 概述

| 字段 | 说明 |
|---|---|
| 业务目标 | 通过由 Lua 插件装配的运行时执行轮次、模型调用与工具 |
| 边界 | 控制面仅加载可信 Lua 插件；普通工具在独立 worker 执行；会话独立存储 |
| 关键概念 | 轮次、插件工具、宿主能力、已提交事件 |

## 功能清单

| 状态 | F 编号 | 可观测结果（主体在触发条件下产生） | design |
|---|---|---|---|
| × | F-RT-001 | 模型调用已注册的 Lua 文本读取工具时，收到符合工具声明的结果 | D-RT-001 |
| × | F-RT-002 | 插件请求读取工作区外文件时，本次调用返回拒绝，不暴露文件内容 | D-RT-001 |
| × | F-RT-003 | 用户重开已提交的会话时，可以读取先前轮次的结果 | D-RT-001 |
| × | F-RT-004 | 需要审批的能力请求收到拒绝时，工具调用以拒绝结算 | D-RT-001 |

## DSH 对照

- [@deepseek-ai/dsh-agent-loop](../../../deepseek-harness/packages/core/agent-loop/package.json)：对照轮次、模型步骤与结算
- [@deepseek-ai/dsh-llm](../../../deepseek-harness/packages/llm/llm/package.json)：参考模型提供方注册
- [@deepseek-ai/dsh-sandbox-policy](../../../deepseek-harness/packages/sandbox/sandbox-policy/package.json)：参考按能力执行的权限策略，不照搬默认权限
- [@deepseek-ai/dsh-fs-local](../../../deepseek-harness/packages/fs/fs-local/package.json)：参考受策略约束的本地文件访问

## 阻塞延后

| 功能或依赖 | 阻塞原因 | 解除条件 |
|---|---|---|
| 第三方插件 | 未验证跨平台系统级隔离 | 验证文件、网络与进程限制后另立设计 |
| 上游会话导入 | 首版只保证自己的会话恢复 | 冻结上游来源和版本，单独验收只读导入 |

## 明确不做

| 排除事项 | 排除原因 |
|---|---|
| 共享上游会话库并双写 | 两个运行时不能同时拥有同一会话状态 |
| 兼容 Cordis 插件 ABI | 新宿主不接受 Node 内部对象和生命周期约定 |
| Lua FFI 或把系统接口交还控制面 | 平台原语只经已登记的宿主操作；控制面不是沙箱 |
| 在出站模型请求上脱敏、入站再还原 | 模型可见输入必须能从会话记录重建；当前 llm 也不分发瀑布事件 |
