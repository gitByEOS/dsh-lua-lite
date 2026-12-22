# 验收契约：本机聊天网页

功能来源：[本机聊天网页](../../docs/features/chat-web.md)；设计：[D-CW-001](../../docs/designs/D-CW-001-local-chat-web.md)、[D-CW-002](../../docs/designs/D-CW-002-lan-listen.md)、[D-PM-004](../../docs/designs/D-PM-004-extra-writable-dirs.md)。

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
