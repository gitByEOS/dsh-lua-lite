# 验收契约：可嵌入侧栏

功能来源：[侧栏](../../docs/features/sidebar.md)；设计：[D-SB-001](../../docs/designs/D-SB-001-embeddable-sidebar.md)。

| 编号 | 功能 | 验收结果 | 方法 | 文件 | 测试 |
|---|---|---|---|---|---|
| AC-SB-001 | F-SB-001 | 历史与实时身份一致，缺失身份明确拒绝，预览修订独立 | Python 纯投影 | `tests/unit/test_sidebar_project.py` | `test_ac_sb_001` |
| AC-SB-002 | F-SB-001 | 两轮历史、重复快照、流式更新及会话切换正确 | 真实 Chromium 加载导出组件 | `tests/e2e/test_sidebar.py` | `test_ac_sb_002` |
| AC-SB-003 | F-SB-002 | 多实例隔离，失败可重试，卸载不接纳异步结果且释放资源 | 真实 Chromium 操作 | `tests/e2e/test_sidebar.py` | `test_ac_sb_003` |
| AC-SB-004 | F-SB-003 | 非编辑 wheel 导出资源在纯内存第二宿主可用，主题与可选能力独立 | 安装来源检查、静态导出与真实浏览器 | `tests/e2e/test_sidebar.py` | `test_ac_sb_004` |
| AC-SB-005 | F-SB-004 | 提问卡在过程内；答完留下题目和答案；收起后已结算卡片隐藏，展开后仍能看到题目和答案 | 真实 Chromium 操作导出组件 | `tests/e2e/test_sidebar.py` | `test_ac_sb_005` |
| AC-SB-006 | F-SB-005 | 成功读取后投影 `display` 带 `起始-结束`；读取中和失败仍只有原路径 | Python 纯投影 | `tests/unit/test_sidebar_project.py` | `test_ac_sb_006` |
| AC-SB-007 | F-SB-006 | 输入框粘贴 PNG 后出现预览；发送时宿主收到该图片。纯文本粘贴进入草稿 | 真实 Chromium 向输入框派发粘贴 | `tests/e2e/test_sidebar.py` | `test_ac_sb_007` |
| AC-SB-008 | F-SB-005 | 成功读取后过程行是 `已读取 文件名:起始-结束`；读取中和失败仍只显示文件名 | 真实 Chromium 看过程行 | `tests/e2e/test_sidebar.py` | `test_ac_sb_008` |
| AC-SB-009 | F-SB-004 | 历史投影留下已答提问和已结算审批；未结算提问不重放 | Python 纯投影 | `tests/unit/test_sidebar_project.py` | `test_ac_sb_009` |

## 执行记录

| 日期 | 范围 | 结果 | 证据与边界 |
|---|---|---|---|
| 2026-12-16 | AC-SB-001–004 | 通过 | 官方 SB 锚点 4/4；独立非编辑 wheel 中 Python 投影/示例 13项、Chromium 7项，合计20 passed，0跳过，11.71秒；纯内存第二宿主、两轮历史/重复重放/修订倒退/终稿、首条发送取得会话身份、多实例单选、失败重试、图片释放、在途销毁、跨会话异步隔离、示例轮询停止与截图中止均通过；真实离线 Application 公开帧直接接入投影通过 |
| 2026-12-22 | AC-SB-005 | 通过 | 开发环境 Chromium 1228：`test_ac_sb_003` `test_ac_sb_005` 通过。`http://127.0.0.1:4180/` 重开 `137fbe77` 后，最后一轮出现「展开这一轮 · 1」，展开后看到「展开后还能看见题目吗」和「能」。未跑非编辑 wheel |
| 2026-12-22 | AC-SB-006 | 通过 | `test_ac_sb_006` 投影通过：成功读取 `display` 带 `1-3`，读取中和失败不加行号。未跑非编辑 wheel |
| 2026-12-22 | AC-SB-007 | 通过 | 官方 SB 锚点 7/7。`test_ac_sb_007` 在 Chromium 1228 通过：粘贴 PNG 后出现预览，发送时宿主收到该图；纯文本粘贴不拦截。未跑非编辑 wheel |
| 2026-12-22 | AC-SB-008、AC-SB-009 | 通过 | 官方 SB 锚点 9/9。`test_ac_sb_008` 过程行显示 `已读取 文件名:起始-结束`；`test_ac_sb_009` 历史投影留下已答提问和已允许审批，未结算提问不重放。未跑非编辑 wheel |

wheel `/tmp/dsh-sidebar-dist/dsh_lua-0.1.0-py3-none-any.whl`，SHA256 `11427a48b595cd4a611f807317b652705bea80cd3907e999b15a4c3219f4db72`；安装来源 `/tmp/dsh-sidebar-verify/lib/python3.13/site-packages`，侧栏9个文件与源码、wheel逐字节一致，不含examples。浏览器为缓存Chromium headless shell 1228；没有调用真实外部模型，没有验收模型截图理解或像素级屏幕捕获。

额外提问回归没有通过：开发环境先被安装来源断言拒绝；独立环境14项均在到达提问前报 `host_operation_failed`，诊断到已有 `workspace_files.directory → descriptor_path(self.root)` 将非文件描述符传入 `fcntl.fcntl`。该无显式工作区边界不属于侧栏改动，本轮不修复、不计通过；显式workspace的侧栏Application回环用例通过。
