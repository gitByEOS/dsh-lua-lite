# D-UI-002 独立问题请求生命周期

> 2026-12-03：问答的绘制表面改为底部重画带，见 [D-UI-006](D-UI-006-print-scrollback.md)。请求、答复和失效仍以本文为准。

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 用户选择与文本答案不能借用工具授权的允许／拒绝表达 |
| 业务/技术背景 | Lua拥有轮次及工具业务；宿主已有等待、信号与随机资源标识原语 |
| 目标边界 | 当前应用的根轮次提问、完整答复、取消失效；不恢复旧待决问题，不增加Python业务兜底 |

## 关联功能

[TUI](../features/tui.md)

## 架构设计

### 用法与接口

```python
# 模型使用普通工具；显示文案与答案标识分开
{"name": "ask_user", "arguments": {"questions": [
    {"id": "target", "prompt": "选择目标", "options": [
        {"id": "local", "label": "本地"}, {"id": "remote", "label": "远端"}]},
    {"id": "notes", "prompt": "补充说明"}
]}}

pending = await app.invoke("list_questions", {"session_id": owner})
request = await app.invoke("get_question", {"request_id": request_id})
accepted = await app.invoke("respond_question", {
    "request_id": request_id, "answers": {"target": "local", "notes": "保留中文原文"},
})
```

### 核心思路

**服务拥有请求与答复，工具只发起并等待，问题不是审批。** 普通Lua native handler复用`host.await("turn.wait")`与`turn.signal`；轮次停止与工具取消都必须先清除待决状态，不能遗留无人回答的挂起执行。

### 分层与组件

```text
模型 → compute许可 → tool_questions → questions → question_requested
                                        ↓
TUI Pop → application接口 → 校验答案 → answered → question_resolved → turn.signal
                                        ↑
轮次停止／工具取消／应用关闭 ──────────→ expired
```

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 参数 | 根对象仅questions；1–20项；每项仅id/prompt/options/multiple；id唯一，1–128字节字母数字下划线连字符 | 拒绝未知字段、漏答与歧义标识 |
| 类型 | 无options为文本且不允许multiple=true；有options为选择，1–100项；multiple为布尔，默认false | 用数据表达三类问题，不维护互斥布尔状态 |
| 选项 | 每项仅id/label，选项id在问题内唯一 | 答案不依赖显示文案 |
| 文本 | 提示、标签、答案为非空有效UTF-8，不含NUL；提示和标签至多16384字节，文本答案至多65536字节；保留答案原文 | 明确外部输入边界且防止无界载荷 |
| 答案 | answers对象恰好覆盖全部问题id；单选是选项id或自定义文本，多选是非空无重复选项id数组或一段自定义文本 | 一次原子结算，非法答案不消耗请求 |
| 请求 | request_id/session_id/root_session_id/turn_id/call_id/state/questions；公开state=pending | 来源可追溯且只返回副本 |
| 事实 | question_requested携带完整请求；question_resolved携带request_id/call_id、state=answered或expired；answered另含answers | 不制造approval事件，不把页面返回当业务结算 |
| 结果 | list返回{questions:[...]}，get返回待决请求或null；respond成功true，未知／重复／过期／跨应用false；非法答案invalid_question_answers | 旧答复不能重开旧任务 |
| 工具结果 | {state:succeeded,value:{request_id,answers}} | 模型拿到问题标识对应的原始答案 |
| 所有权 | root-only；子工具请求拒绝question_root_required；list只列指定根owner，不合并其他会话或子树 | 当前根用户可可靠回答，先消除子问题无人可答挂起 |
| 标识 | 复用随机resource_id；待决表仅属于当前应用 | 不可枚举标识并隔离不同应用实例 |
| 取消 | cancel_turn、interrupt、stop、关闭使请求expired；原生工具任务取消先向Lua取消所属轮次再排空；工具等待异常也清理 | Python等待者取消不能留下Lua请求，宿主不按工具名分流业务 |
| 恢复 | 只保存事实；冷启动不重建待决表 | 旧执行不存在，旧问题必须失效 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 用allow/deny承载答案 | 问答与授权职责冲突 |
| Python保存问题或补答 | 重复Lua业务状态，违反分层 |
| 子代理直接等待用户 | 没有现成可靠根路由，存在无人可答挂起 |
| 关闭Pop即拒绝或授权 | 返回仅改变界面；停止所属轮次才使问题失效 |
| 原生工具取消后无限屏蔽取消 | 会留下pending并阻塞排空 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | pending只能转为answered或expired，终态立即移出待决表且至多结算一次 |
| 不变量 | 答复不新开轮次、不调用授权答复服务；要求审批的问答许可拒绝而非生成审批 |
| 不变量 | list不跨owner泄露；跨应用、未知及旧标识查询null、答复false |
| 约束 | 既定get/respond只有request_id，没有调用者身份，request_id是应用内能力令牌；无法识别持有合法令牌的其他根调用者，不能虚报此边界已鉴权 |
| 约束 | 真正TUI验收必须操作Pop，内部Lua／嵌入测试不能代替终端验收 |
| 边界条件 | 允许并发请求独立答复，错误唤醒重新检查自身状态；关闭观察不会取消问题 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-12-02 | 修订 | 按授权目标落实root-only与独立生命周期，令牌边界已告主会话；由主会话核对实现和真实TUI验收 |
