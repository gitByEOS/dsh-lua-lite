# D-SB-001 可嵌入侧栏

## 背景与目标

侧栏是公开事件的投影与浏览器交互组件，不拥有应用、模型、HTTP 或宿主页面。其他项目只需托管导出的静态文件，提供快照与动作即可接入。

## 关联功能

F-SB-001、F-SB-002、F-SB-003、F-SB-006，见[侧栏功能](../features/sidebar.md)与[验收契约](../../tests/contracts/sidebar_contract.md)。

## 架构设计

```text
公开事件 → project_event/project_session_events → 宿主快照 → view.update
                                                       ↑
用户动作 → actions → 宿主应用/传输 ────────────────────────┘
```

- `Sidebar.mount(container, actions)` 返回 `update(snapshot)` 与 `unmount()`，组件不请求网络、不创建轮询。
- 快照是当前会话完整有序事件列表；`session_id` 改变即清空旧视图。重复快照幂等，草稿同身份更新。
- 投影身份来自公开帧的 `session_id`、`turn_id`、`seq`；预览来自 `stream_id`，用 `revision` 拒绝倒退。已知可展示帧缺身份抛出 ValueError，未知帧忽略。身份不由宿主数组长度生成。
- 截图由可选 `onCapture` 返回 Blob，编码由宿主完成；组件只管理预览与提交。示例的 DOM 重绘截图不是像素级屏幕捕获。
- 输入框粘贴图片时，把剪贴板里的 JPEG／PNG 收成与截图相同的预览，发送时仍走 `onSay` 的图片参数。纯文本粘贴仍进入草稿。文档附件不在本切片。
- 宿主负责订阅、定时器和网络请求的取消。组件负责自身监听、对象 URL 与异步动作生命周期；卸载后不接纳异步结果。
- 可选动作未配置时不提供相关交互；动作返回 `{ok: boolean, message?: string}`，失败保留输入及重试入口。
- 样式只作用于组件，自带背景与盒模型，通过 CSS 变量定制；实例间状态、表单选项和资源隔离。默认对话暗色见 [UI 样式规范](ui-styling.md)。
- 快照可选带上 `model`、`effort`、`max_context`、`usage`。有模型名时工具条画出模型、档位和环形进度。占用数字只来自宿主快照，组件不估算。

## 不变量与约束

不新增框架、生产依赖、兼容旧入口分支、应用服务器或第二套智能体循环；宿主决定 HTTP/SSE/WebSocket/内存来源。安全校验位于投影、快照、图片和动作边界，审批必须展示实际操作。
