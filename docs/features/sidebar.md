# 可嵌入侧栏

## 功能清单

| 状态 | 编号 | 用户可观测结果 | 设计 |
|---|---|---|---|
| ✓ | F-SB-001 | 切换会话与重放历史时，每轮问题和回答独立，流式更新不重复、不倒退 | D-SB-001 |
| ✓ | F-SB-002 | 同页多个侧栏独立工作；发送、提问与审批失败后可重试，关闭后不继续更新 | D-SB-001 |
| ✓ | F-SB-003 | 任意项目托管导出资源即可接入，无需打字示例或专用服务，可定制主题与截图 | D-SB-001 |
| ✓ | F-SB-004 | 提问和审批出现在本轮过程中。提交成功后卡片留下题目和答案。收起这一轮时已结算卡片一起隐藏；展开后仍能看到题目和答案。重开历史后，已结算提问仍有展开按钮。未结算卡片仍可作答 | D-SB-001 |
| ✓ | F-SB-005 | `read_file` 与 `read_skill` 成功后，过程行显示 `已读取 文件名:起始-结束`。读取中或失败时只显示文件名 | D-SB-001 |
| ✓ | F-SB-006 | 用户在输入框粘贴 JPEG 或 PNG 后，输入区出现预览；发送时图片交给宿主。纯文本粘贴仍进入草稿 | D-SB-001 |
| ✓ | F-SB-007 | `glob` 与 `grep` 的过程行在「正在检索」或「已检索」后显示 `display` 原文。有具体路径和模式时看到 `路径 中 pattern`，没有具体路径时只看到 pattern | D-SB-001 |

## 接入

静态文件导出：`python -m dsh_lua.channels.sidebar --assets ./static/sidebar`。

```javascript
import { Sidebar } from './sidebar/sidebar.js'
const view = Sidebar.mount(document.querySelector('#assistant'), {
  onSay: async (text, images) => ({ ok: true }),
})
view.update({ session_id: 'demo', running: false, error: null, events: [
  { id: 'question-1', kind: 'user', turn_id: 'turn-1', text: '你好' },
  { id: 'answer-1', kind: 'draft', turn_id: 'turn-1', text: '你好，有什么需要帮忙的？' },
] })
// 项目关闭页面区域时同时停止自己的订阅
view.unmount()
```

页面加载 `sidebar/sidebar.css`，挂载容器由宿主提供高度。数据不必来自 Python；自行构造符合契约的快照也可使用。Python 调用 `project_event(frame)` 或 `project_session_events(frames)`，输出可直接放入快照，不补编号。

### 快照与事件

`snapshot` 必填 `session_id: string|null`、`running: boolean`、`events: SidebarEvent[]`；可选 `error: string|null`、`workspace`、`permission`、`branch`、`changes`（`added` 与 `deleted` 为非负整数）、`model`、`effort`、`max_context`、`usage`。有 `model` 时工具条显示模型名；有 `effort` 时跟在模型名后。有合格 `usage` 和 `max_context` 时环形进度按 `round(input_tokens / max_context * 100)` 填充，环旁不写百分比。指向圆环时弹出与提交提示同样式的气泡；有占用时写已使用百分比和 k/m token，有缓存读取字段时再写一位小数的缓存命中率，否则有窗口写窗口，没有写未声明窗口。缺用量或窗口时画灰色空环。事件按到达顺序排列；同会话中已出现的事件不能删除、换序或复用身份，草稿允许更新文本，修订递增。新会话使用不同 session_id。

每个事件必填非空字符串 `id`、`kind`；`turn_id` 关联轮次，工具另有 `call_id`，提问与审批另有 `request_id`。Python 的正式事件身份使用公开帧的 session_id/seq，预览使用 session_id/turn_id/stream_id，故须传入完整公开帧而非剥掉身份的正文。未知公开帧返回 None；已知帧缺身份显式报错。

### 动作与图片

所有动作返回 Promise<{ok: boolean, message?: string}>；抛异常也视为失败并保留重试入口。

| 动作 | 参数 | 能力 |
|---|---|---|
| onSay | text, Blob[] | 发送；编码与上传由宿主完成 |
| onStop | 无 | 停止当前轮 |
| onNewSession | 无 | 新建会话；宿主推送新的快照 |
| onAnswer | requestId, answers | 回答问题 |
| onDecide | requestId, decision | 审批，decision 为 allow/deny |
| onCapture | AbortSignal | 可选截图，返回 Blob 或 null；中止时清理宿主覆盖层 |
| onCommit | 无 | 可选提交；点击后由宿主把提交请求交给当前会话 |

未配置的动作不提供按钮或显示只读状态；onCapture 不使用通用动作回执，而直接返回图片。截图限制为最多八张、单图不超过 10 MiB，使用 image/png、image/jpeg、image/webp、image/gif。输入框粘贴只收 JPEG／PNG，单图不超过 5 MiB，与后端图片输入一致。宿主上传协议与后端仍须进行自己的输入校验。

### 主题与销毁

在挂载元素设置 `--sidebar-background`、`--sidebar-color`、`--sidebar-muted`、`--sidebar-border`、`--sidebar-surface`、`--sidebar-accent` 可定制颜色。组件不读宿主 DOM；需要截图时由宿主提供实现。轮询和网络的创建者负责停止，先停止数据源，再调用 unmount；组件会中止传给截图的信号并释放预览 URL。

[验收契约](../../tests/contracts/sidebar_contract.md)区分源码单测、真实浏览器行为与独立安装包验证，不以假模型或静态快照冒充外部模型执行。
