# 验收契约：本机聊天网页

功能来源：[本机聊天网页](../../docs/features/chat-web.md)；设计：[D-CW-001](../../docs/designs/D-CW-001-local-chat-web.md)、[D-CW-002](../../docs/designs/D-CW-002-lan-listen.md)、[D-CW-003](../../docs/designs/D-CW-003-toolbar-model-usage.md)、[D-PM-004](../../docs/designs/D-PM-004-extra-writable-dirs.md)、[D-TM-003](../../docs/designs/D-TM-003-disable-team-mode.md)、[D-CL-007](../../docs/designs/D-CL-007-tls-trust.md)。

| 编号 | 功能 | 验收结果 | 方法 | 文件 | 测试 |
|---|---|---|---|---|---|
| AC-CW-001 | F-CW-001 | 安装入口解析工作区与端口；页面含会话名单和侧栏挂载点 | 解析参数并读包内页面 | `tests/unit/test_chat_web.py` | `test_ac_cw_001` |
| AC-CW-002 | F-CW-002 | 假模型下发送后快照出现用户句和回复，同一会话可再发 | 进程内 Desk + 假模型 | `tests/unit/test_chat_web.py` | `test_ac_cw_002` |
| AC-CW-003 | F-CW-003 | 运行中停止后 running 为假，随后可以再发 | 假模型阻塞到取消 | `tests/unit/test_chat_web.py` | `test_ac_cw_003` |
| AC-CW-004 | F-CW-004 | 未决审批可拒绝；未知请求失败且不假装已答复 | 假模型发出审批 | `tests/unit/test_chat_web.py` | `test_ac_cw_004` |
| AC-CW-005 | F-CW-005 | 选定根会话后快照含原问答，再发送仍用同一会话标识 | 先跑一轮再新开 Desk 续聊 | `tests/unit/test_chat_web.py` | `test_ac_cw_005` |
| AC-CW-006 | F-CW-006 | 新建后 session_id 为空且事件为空，下一句得到新标识 | 进程内 Desk | `tests/unit/test_chat_web.py` | `test_ac_cw_006` |
| AC-CW-007 | F-CW-007 | 错误 Host、跨站 Origin 或缺少自定义头的 POST 被拒绝 | 本机 HTTP | `tests/unit/test_chat_web.py` | `test_ac_cw_007` |
| AC-CW-008 | F-CW-008 | 名单只有根会话；提交子会话标识失败且不进入运行 | 构造根与子后列举、选定 | `tests/unit/test_chat_web.py` | `test_ac_cw_008` |
| AC-CW-009 | F-CW-009 | 有分支名时快照带该分支；没有 Git 头时分支为空 | 临时工作区写入 Git 头后读快照 | `tests/unit/test_chat_web.py` | `test_ac_cw_009` |
| AC-CW-010 | F-CW-010 | 页面左侧有「新会话」；挂载侧栏时不传新建动作 | 读包内页面和脚本 | `tests/unit/test_chat_web.py` | `test_ac_cw_010` |
| AC-CW-011 | F-CW-011 | 默认解析监听为 `127.0.0.1`；绑 `0.0.0.0` 后本机局域网 Host 可取页面，陌生 Host 仍 403 | 解析参数并起本机 HTTP | `tests/unit/test_chat_web.py` | `test_ac_cw_011` |
| AC-CW-012 | F-CW-012 | 有改动时快照给出新增和删除行数。点击提交后当前会话出现固定提交请求，宿主不写 Git 提交。没有改动时拒绝且不启动轮次。侧栏脚本里提交按钮在「提交」文字前挂上与分支名相同的图标，无改动提示为「无任何修改可提交」，并且不再询问说明 | 临时 Git 仓库读快照并触发提交轮次，并读侧栏脚本 | `tests/unit/test_chat_web.py` | `test_ac_cw_012` |
| AC-CW-013 | F-CW-013 | 解析 `danger-full-access` 成功；省略仍是 `read-only`；非法权限名被拒绝。该档启动后 Bash 能写工作区外的文件 | 解析参数，并以该档跑一条写到工作区外的命令 | `tests/unit/test_chat_web.py` | `test_ac_cw_013` |
| AC-CW-014 | F-CW-014 | 重复额外目录被收成数组；`workspace-write` 启动后 Bash 能写该目录，快照权限仍是 `workspace-write` | 解析参数，并以可写档跑一条写到额外目录的命令 | `tests/unit/test_chat_web.py` | `test_ac_cw_014` |
| AC-CW-015 | F-CW-005 | 上一轮提问答复并结束后，快照留下题目和答案；再发送时不把该提问重新变成待答 | 假模型先提问再续聊，读快照 | `tests/unit/test_chat_web.py` | `test_ac_cw_015` |
| AC-CW-016 | F-CW-015 | 省略档位时解析结果和快照都是 `high`；传入 `xhigh` 时快照仍是 `xhigh`。`模型名[128k]` 解析出裸名。侧栏脚本把 Extra High 收成 `xhigh`，工具条保留更改、提交、权限、分支 | 解析参数、假模型读快照，并读侧栏脚本 | `tests/unit/test_chat_web.py` | `test_ac_cw_016` |
| AC-CW-017 | F-CW-016 | 声明窗口且假模型给出公开用量后，快照带 `usage` 与 `max_context`。侧栏按 `round(input_tokens / max_context * 100)` 填环，环旁不写百分比。脚本在指向圆环时写出与提交提示同类的气泡文案：已使用百分比，以及已用和窗口的 k/m token；有缓存读取时再写一位小数命中率，部分命中不写成 100%；超过窗口仍按 100% 并标超限 | 假模型带 usage 跑一轮后读快照，并读侧栏脚本和样式 | `tests/unit/test_chat_web.py` | `test_ac_cw_017` |
| AC-CW-018 | F-CW-017 | 声明和网关都没有窗口，或没有公开用量时，快照不写默认窗口、不写假 0。侧栏脚本在缺值时画灰色空环，不写 `0%`。空环悬停仍走同一气泡：有窗口写窗口，没有写未声明窗口 | 无窗口启动并读快照，并读侧栏脚本和样式 | `tests/unit/test_chat_web.py` | `test_ac_cw_018` |
| AC-CW-019 | F-CW-016 | 未声明窗口时，网关 `/api/show` 给出的 `context_length` 进入快照 `max_context`；显式 `模型名[窗口]` 覆盖网关值。网关窗口不写入应用压缩阈值 | 本地假网关返回 context_length 后读快照和应用窗口 | `tests/unit/test_chat_web.py` | `test_ac_cw_019` |
| AC-CW-020 | F-CW-018 | 侧栏脚本在输入框粘贴时接收 JPEG／PNG，并走与截图相同的预览；纯文本粘贴不拦截 | 读侧栏脚本 | `tests/unit/test_chat_web.py` | `test_ac_cw_020` |
| AC-CW-021 | F-CW-019 | 解析到 `--disable-team-mode`；带该旗帜启动后，新会话和已存开启会话的模型请求都不含四个 `team_task_*` | 解析参数，假模型读请求工具名单 | `tests/unit/test_chat_web.py` | `test_ac_cw_021` |
| AC-CW-022 | F-CW-020 | 解析到 `--tls-trust`；未配置时自签 HTTPS `/api/show` 读不到窗口；配置额外 CA 后读到 `context_length` | 解析参数，对本机自签 HTTPS 假网关读窗口 | `tests/unit/test_chat_web.py` | `test_ac_cw_022` |

## 执行记录

| 日期 | 范围 | 结果 | 证据与边界 |
|---|---|---|---|
| 2026-12-22 | AC-CW-001–008 | 通过 | 官方 CW 锚点 8/8。可编辑环境 `pytest tests/unit/test_chat_web.py` 8 通过。DiamondSpins 启动器打开 `http://127.0.0.1:4180/`，真实模型 `qwen3.8-flash` 发送后页面出现回复「收到」，名单出现该会话。未跑独立安装包，未覆盖上游 Web 全量界面 |
| 2026-12-22 | AC-CW-009–010 | 通过 | 官方 CW 锚点 10/10。`pytest tests/unit/test_chat_web.py` 10 通过。重启后的 `http://127.0.0.1:4180/` 工具条显示 `master`，可见「新会话」只在左侧。未跑独立安装包 |
| 2026-12-22 | AC-CW-011 | 通过 | 官方 CW 锚点 11/11。`pytest tests/unit/test_chat_web.py` 11 通过。DiamondSpins 启动器创建 `planner` worktree 后，`http://10.90.0.2:4180/` 返回页面并挂上对话栏，工作区为 `/Users/bole/Lotsa/DiamondSpins-planner`，分支 `planner`。陌生 Host 403。未跑独立安装包 |
| 2026-12-22 | AC-CW-012 | 通过 | 官方 CW 锚点 12/12。`pytest tests/unit/test_chat_web.py` 12 通过。`http://127.0.0.1:4199/` 工具条显示 `更改 +1548 -39` 和「提交」，点击后询问提交说明。`http://127.0.0.1:4180/` 显示 `更改 +0 -0`。未跑独立安装包，未在策划 worktree 上真正提交 |
| 2026-12-22 | AC-CW-013 | 通过 | `feat_check.sh . TL CW` 中 CW 13/13。可编辑环境同上 24 通过。解析 `danger-full-access` 成功，省略仍是只读，非法名被拒绝。该档启动后假模型调用 Bash，工作区外文件写成 `outside`。未跑独立安装包 |
| 2026-12-22 | 策划新建分支推送 | 通过 | `launch-web.sh planner-push` 建出 `/Users/bole/Lotsa/DiamondSpins-Planner-planner-push`，页面 `http://127.0.0.1:4183/` 显示分支 `planner-push` 和「完全访问」。新会话发送「改一处 src 代码并推送到本地服务器」后，`src/Common.lua` 增加 `-- planner-push-probe-2`，服务器包 `2612221647_9f8b13af803e3b97925aceb7589c1c4d.zip` 内 `Common.luac` 含该注释。真实模型 `qwen3.8-flash`。未提交 |
| 2026-12-22 | AC-CW-014 | 通过 | 官方 CW 锚点 14/14。可编辑环境解析重复额外目录；`workspace-write` 假模型调用 Bash 后，家目录下额外目录写出 `pushed`，快照权限仍是 `workspace-write`。未重跑独立安装包 |
| 2026-12-22 | AC-CW-014 | 通过 | 旗帜改为 `--extra-writable-dir` 后重跑。官方 CW 锚点 14/14。同一组 30 项通过。旧旗帜 `--additional-writable-root` 被拒绝，退出码 2。未重跑独立安装包 |
| 2026-12-22 | AC-CW-012 | 通过 | 官方 CW 锚点 14/14。`pytest tests/unit/test_chat_web.py` 14 通过。`launch-web.sh master` 以 `workspace-write` 打开 `http://127.0.0.1:4180/`，工具条显示「可写」、`planner-master`、`更改 +1 -0`，提交按钮文字前有分支图标。取消说明后仍是未提交。填入 `planner commit button probe` 后，`planner-master` 得到 `d59e70f914`，页面变为 `更改 +0 -0`。未跑独立安装包 |
| 2026-12-22 | AC-CW-012 | 通过 | 提交改为当前会话执行后重跑。官方 CW 锚点 14/14。同上 14 通过。假模型下点击提交只出现固定请求，Git 头仍是 `seed`。`http://127.0.0.1:4180/` 点击提交后没有说明框，会话出现该请求。真实模型 `qwen3.8-flash` 查看 status／diff／log 后提交 `src/Common.lua`，得到 `10648a3207`，说明为 `planner agent commit probe`，未推送，页面变为 `更改 +0 -0`。未跑独立安装包 |
| 2026-12-22 | AC-CW-012 | 通过 | 无改动提示改到按钮上方后重跑。官方 CW 锚点 14/14。`pytest tests/unit/test_chat_web.py` 14 通过。`http://127.0.0.1:4180/` 在 `更改 +0 -0` 时点击「提交」，按钮上方出现「无任何修改可提交」，提示留在对话栏内，对话里不再出现 `nothing_to_commit`。未跑独立安装包 |
| 2026-12-22 | AC-CW-015 | 通过 | 官方 CW 锚点 15/15。`test_ac_cw_015` 通过：假模型提问并答复后，快照留下答案；续聊不把该提问重新变成待答。未跑独立安装包 |
| 2026-12-22 | AC-CW-016–018 | 通过 | 官方 CW 锚点 18/18。`pytest tests/unit/test_chat_web.py` 18 通过。省略档位快照为 `high`；`fake[128k]` 带公开用量后快照有 `25600/128000`。侧栏假快照把 Extra High 显示成 `xhigh`，环填 20%，悬停 `25600 / 128000 · 20%`；超限满环并标超限。重启后的 `http://127.0.0.1:4181/` 显示 `qwen3.8-flash high`、灰色空环，悬停「未声明窗口」，更改 `+5 -8`、可写、`scratcher-retest` 仍在。该页 `MODEL` 未声明窗口，历史用量 `33688` 不画比例。本机 `11434` 当时未在听，未再跑真实模型新轮。未跑独立安装包 |
| 2026-12-22 | AC-CW-016–019 | 通过 | 官方 CW 锚点 19/19。`pytest tests/unit/test_chat_web.py` 19 通过。未声明窗口时假网关 `/api/show` 的 `353000` 进入快照；显式 `[128k]` 覆盖网关值，且不写入压缩阈值。百分比按 `round`。重启后的 `http://127.0.0.1:4181/` 快照 `max_context` 为网关 `qwen3.8-flash.context_length` `353000`。未选会话时灰空环，悬停「窗口 353k」，不写 `0%`。选定历史会话后用量 `33688`，环旁 `10%`，悬停 `33688 / 353000 · 10%`，环 `10, 100`。更改 `+5 -8`、可写、`scratcher-retest` 仍在。真实模型历史用量，未再发新轮。工作台 `4117` 当时未在听，未重启。未跑独立安装包 |
| 2026-12-22 | AC-CW-017–018 | 通过 | 官方 CW 锚点 19/19。`pytest tests/unit/test_chat_web.py` 19 通过。环旁不再写百分比。`http://127.0.0.1:4181/` 先读到 `qwen3.8-flash high`、环 `10, 100`、无 `model-percent`。指向圆环后气泡为「已使用 10% 上下文」和「33.7k / 353k token」。新会话空环气泡为「窗口 353k」。随后选回原会话。静态资源刷新，未重启。未跑独立安装包 |
| 2026-12-22 | AC-CW-017、AC-CW-020 | 通过 | 官方 CW 锚点 20/20。`pytest tests/unit/test_chat_web.py` 20 通过。`http://127.0.0.1:4181/` 先读到原会话用量 `33688`、缓存读取 `32768`。指向圆环后气泡三行：「已使用 10% 上下文」「33.7k / 353k token」「缓存命中 97.3%」。输入框粘贴 PNG 后出现预览，发送按钮仍在。验收后刷新清掉预览，会话仍是原会话。静态资源刷新，未重启。文档附件未做。未跑独立安装包 |
| 2026-12-23 | AC-CW-021 | 通过 | 官方 CW 锚点 21/21。`pytest tests/unit/test_chat_web.py` 21 通过。带 `--disable-team-mode` 后新会话和已存开启会话的模型请求都不含四个 `team_task_*`。未重跑独立安装包，未重启 4183 |
| 2026-12-23 | AC-CW-022 | 通过 | 官方 CW 锚点 22/22。`test_ac_cw_022` 通过。可编辑聊天页连 `https://10.90.0.2:11432`，`/api/show` 给出窗口 `1000000`，真实回复 `TLS_OK`。策划 vendor wheel SHA256 `1becd0ebd75381a0eace4c80d1bc0afaa9c26ed72ce1ea1ea994275434793d25` 启动 `http://10.90.0.2:4180/`，真实回复 `PLANNER_TLS_OK`。Playwright Chromium 未安装，未做浏览器点击。未跑 dsh-lua 独立安装包验收环境 |
