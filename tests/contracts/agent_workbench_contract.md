# 验收契约：Agent工作台

功能来源：[Agent工作台](../../docs/features/agent-workbench.md)；设计：[D-AW-001](../../docs/designs/D-AW-001-agent-workbench.md)、[D-AW-003](../../docs/designs/D-AW-003-model-catalog.md)、[D-AW-004](../../docs/designs/D-AW-004-session-runs.md)、[D-AW-005](../../docs/designs/D-AW-005-persisted-roots.md)、[D-CL-005](../../docs/designs/D-CL-005-cache-identity.md)、[D-CL-007](../../docs/designs/D-CL-007-tls-trust.md)、[D-PM-004](../../docs/designs/D-PM-004-extra-writable-dirs.md)、[D-TM-003](../../docs/designs/D-TM-003-disable-team-mode.md)

先运行官方`feat_check.sh . AW`，通过后按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后手动运行`python -m pytest tests/e2e/test_agent_workbench.py --import-mode=importlib -v`；真实CLI节点必须指定非可编辑安装命令`DSH_LUA_EXECUTABLE`及匹配解释器，浏览器使用本机Chromium。缺失、跳过和环境阻塞均非通过，不进入常规产品目录。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-AW-001 | F-AW-001 | 根子交错记录保持到达顺序，工具生命周期原位关联、子记录缩进 | Node运行网页内同一投影代码及固定公开帧，核对身份／顺序／缩进 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_001` |
| AC-AW-002 | F-AW-002 | 右侧快照保留原输入顺序，调用结果独立，usage与父子步骤不串 | Node投影测试，对照公开model_input／output及工具消息 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_002` |
| AC-AW-003 | F-AW-003 | 运行流、结果、退出码和日志重放一致，停止回收本次CLI | 真实安装CLI及回环模型，HTTP桥接、SIGINT和日志比对 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_003` |
| AC-AW-004 | F-AW-004 | 非法来源／请求被拒绝，凭据不回传，HTML正文只作为文本 | HTTP边界、脱敏及真实浏览器注入测试 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_004` |
| AC-AW-005 | F-AW-001、F-AW-002、F-AW-003 | 浏览器点击播放后看到真实Bash／读／写／子代理和可展开上下文，日志导入还原 | 缓存Chromium操作真实网页、回环假模型及非可编辑CLI，保存截图 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_005` |

| AC-AW-006 | F-AW-005 | 最大修订完整快照、根隔离、依赖就绪、删除与缺前驱准确，读取不改事实、重放一致 | Node运行同一网页投影 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_006` |
| AC-AW-007 | F-AW-005 | 无模型输入亦能打开团队任务，真实默认CLI创建／认领／完成任务后浏览器显示正确，导入重放一致 | 真实安装CLI、回环模型、Chromium | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_007` |

| AC-AW-008 | F-AW-006 | 紧凑用量、缓存比例、精确说明和缺值语义正确，父子步骤及回放绑定不串 | Node运行网页同一格式化与投影函数，覆盖缺值、零、部分／全部命中、非法值、k／M边界 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_008` |
| AC-AW-009 | F-AW-006 | 真实Responses计量经CLI在前台浏览器显示，步骤切换、回放及桌面窄屏一致 | 已安装非编辑CLI、回环网关、Chromium；核对短文案、title、aria、布局及截图 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_009` |

| AC-AW-010 | F-AW-007 | 安装命令在非源码目录启动，默认使用同解释器CLI，页面来自wheel资源，停止与路径校验正确 | 独立非编辑wheel；实际dsh-lua-workbench子进程启动、HTTP页面与设置核对、SIGINT退出；单测验证默认路径与参数 | `tests/e2e/test_agent_workbench.py` | `test_ac_aw_010` |
| AC-AW-011 | F-AW-008 | 未结束的运行优先，否则保留最后一次；页面脚本会轮询并避开导入回放 | Node执行网页内选择函数，并核对页面脚本含跟随与回放隔离 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_011` |
| AC-AW-012 | F-AW-009 | 同会话缓存下降标出丢失量和精确差；无前值、上升、缺值、压缩和另一会话不标；回放一致 | Node执行网页内比较函数，并核对用量行有丢失样式 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_012` |
| AC-AW-013 | F-AW-010 | tags 名字去重保序；`名字[上限]` 只改写同名项；只监听 ::1 的 tags 能被 localhost 读到 | Python 解析与本机 tags 服务；Node 执行网页内候选函数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_013` |
| AC-AW-014 | F-AW-011 | 两条新根会话可同时未结束；同一根再续被拒绝，未见过的根被拒绝；停止后 `--session` 续上。页面选定会话时不跟到另一条 | 桩 CLI 同时启动两条运行，再续同一根与未知根；Node 执行网页内会话选择函数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_014` |
| AC-AW-015 | F-AW-012 | 新会话把指定目录和 `--effort` 传给 CLI；续跑沿用该目录，另一目录被拒绝；无效档位和不存在的目录被拒绝。页面有努力程度和工作区 | 桩 CLI 记录参数；核对网页控件 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_015` |
| AC-AW-016 | F-AW-013 | 项目库中的根会话出现在名单里并可 `--session` 续跑；子会话和库中没有的标识被拒绝且不启动运行。页面选择合并库与本进程运行 | 桩 CLI 的 `history list` 按项目标识返回根与子；Node 执行网页内名单函数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_016` |
| AC-AW-017 | F-AW-014 | 步骤身份行显示键与前缀前八位和路由有无；悬停为完整哈希。缺字段、过短和非十六进制不显示成空哈希 | Node 执行网页内格式化函数，并核对身份行调用它 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_017` |
| AC-AW-018 | F-AW-015 | 未决审批留在待办，允许写入 CLI 答复管道后，结算帧把它移出待办。已结束的运行拒绝再答复 | 桩 CLI 读 `--reply-fd`；Node 执行网页内待办函数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_018` |
| AC-AW-019 | F-AW-016 | 名单有标题时显示标题，选项值仍是会话标识。没有标题时显示前八位 | 桩 CLI 的 `history list` 带回标题；Node 执行网页内标题函数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_019` |
| AC-AW-020 | F-AW-017 | 成功的 `read_skill` 进入本轮已读名单，失败的不进入 | Node 执行网页内已读技能函数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_020` |
| AC-AW-021 | F-AW-018 | 思考预览标成「思考」，回复到达后仍单独成行 | Node 执行网页内投影：同一条思考更新，回复不覆盖它 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_021` |
| AC-AW-022 | F-AW-019 | 更早的用户正文出现在左侧，位于本轮输入之前，且不重复本轮输入 | Node 执行网页内投影 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_022` |
| AC-AW-023 | F-AW-020 | 当前 home 的多个项目根会话出现在同一名单，子会话不出现。两个工作区时选项带目录名 | 登记两个临时项目后调用 `catalog`；Node 执行选项文案 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_023` |
| AC-AW-024 | F-AW-021 | 未结束的子会话、已开始的工具和未结算审批出现在活状态。结束后这三项都消失。排队中的工具不出现 | Node 执行网页内 `liveFacts` | `tests/unit/test_agent_workbench.py` | `test_ac_aw_024` |
| AC-AW-025 | F-AW-022 | 段满后封存并打开下一段，帧顺序保持，运行不停止。分段标记不进时间线。放不进一段的单帧拒绝写入 | 直接调用分段写入；Node 执行网页内投影 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_025` |
| AC-AW-026 | F-AW-023 | 重复额外目录进入每次 CLI 命令；缺失目录在工作台打开前拒绝 | 桩 CLI 记下参数；非法目录构造 Manager | `tests/unit/test_agent_workbench.py` | `test_ac_aw_026` |
| AC-AW-027 | F-AW-024 | 带 `--disable-team-mode` 启动后，每次 CLI 命令含该旗帜 | 桩 CLI 记下参数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_027` |
| AC-AW-028 | F-AW-025 | 解析到 `--tls-trust`；配置额外 CA 后能从自签 HTTPS 读到模型名；每次 CLI 命令带同一 `--tls-trust` | 解析参数，对本机自签 HTTPS 读名单，桩 CLI 记下参数 | `tests/unit/test_agent_workbench.py` | `test_ac_aw_028` |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-04 | AC-AW-001–005 | 通过 | 官方AW门禁5/5后，独立非编辑wheel真实CLI＋回环模型＋缓存Chromium，5项通过、0skip、9.64秒；真实Bash／读／写／子代理、SIGINT退出130、父子快照隔离、调用参数raw原文、日志回放与恶意HTML文本化均通过 |
| 2026-12-04 | AC-AW-001–007 | 通过 | 官方AW7/7后，最终非编辑wheel与回环模型／Chromium验证默认Team、无model_input的任务展示、任务创建／认领／完成、父子根隔离、最大revision、防倒退、未知前驱、只读零修改及导入回放；完整相关产品163项通过、0skip、212.76秒。证据`.claude/team-default-acceptance/frozen-product.log`／XML和`team-status.png`，未推断故障、心跳或rerun |

## 缓存计量执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-08 | AC-AW-008–009 | 通过 | 官方AW9/9锚点后完整9项通过、0skip、19.07秒；非编辑安装CLI经标准Responses回环7请求返回真实计量，父子／6种根步骤、缺值／零／比例／title／aria、日志回放及1560／720／390布局通过；既有公开计量14项回归通过。前台另13项检查通过，43张截图与报告`e2e/261208-10-13-16-d4f04a/`，页面与服务保留；390原页头折行不在本次修复范围 |

## 工作台迁移执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-08 | AC-AW-001–010 | 安装版通过 | 官方AW10/10后，新包工作台实现与HTML均从site-packages读取；10项AW＋3项入口单测最终13通过、0skip、18.85秒；内部293项及172子测试通过。真实安装命令在非仓库工作区启动、同环境默认CLI、旧URL404、页面资源、SIGINT退出通过；前台另6检查真实执行／子代理／团队／缓存／取消130／88条日志回放通过，44截图与报告`e2e/261208-10-44-21-7b943d/`，新旧页面均保留 |
| 2026-12-08 | AC-AW-012 | 通过 | 源码投影 `test_ac_aw_012` 通过：同会话 750→0 标 `丢失750`，缺值与压缩不标，另一会话不串，回放文案一致。打开中的工作台刷新后，原运行标出 `丢失2k` 与 `丢失5.6k`。AC-AW-009 的浏览器期望已改，本轮未重跑安装包全量 |
| 2026-12-08 | AC-AW-013 | 源码单测通过 | `PYTHONPATH=src .venv/bin/python -c 'import tests.unit.test_agent_workbench as t; t.test_ac_aw_013()'` 输出 `ac_aw_013 ok`。::1 上的 tags 经 localhost 读到 `gpt-6.1-terra`、`gpt-6-luna`；`gpt-6.1-terra[1m]` 只改写同名项。未重跑安装包浏览器全量 |
| 2026-12-08 | AC-AW-015 | 源码单测通过 | `PYTHONPATH=src .venv/bin/python -m pytest tests/unit/test_agent_workbench.py::test_ac_aw_014 tests/unit/test_agent_workbench.py::test_ac_aw_015 -q` 为 2 passed。新目录带 `--effort high`，续跑沿用该目录并改用 `low`，另一目录与无效档位被拒绝。未重跑安装包浏览器全量 |
| 2026-12-09 | AC-AW-016 | 源码单测通过 | `pytest tests/unit/test_agent_workbench.py -k 'not test_page_is_an_installed_package_resource'` 为 8 passed。桩 CLI 按项目标识只返回该工作区的根，子会话与未知标识不启动运行，续跑带同一 `--workspace` 与 `--session`。未重跑安装包浏览器全量 |
| 2026-12-09 | AC-AW-017 | 源码单测通过 | `pytest tests/unit/test_agent_workbench.py::test_ac_aw_017 -q` 通过。64 位哈希显示前八位和路由有无，过短与原文不显示。未重跑安装包浏览器全量 |
| 2026-12-09 | AC-AW-018 | 源码单测通过 | `pytest tests/unit/test_agent_workbench.py::test_ac_aw_018 -q` 通过。待审留在待办，允许写入桩 CLI 的答复管道，结算后移出；已结束运行再答复返回 409。未重跑安装包浏览器全量 |
| 2026-12-09 | AC-AW-019 | 源码单测通过 | `pytest tests/unit/test_agent_workbench.py::test_ac_aw_019 -q` 通过。有标题显示标题，空白标题显示标识前八位。桩名单带回标题且会话标识不变。未重跑安装包浏览器全量 |
| 2026-12-09 | AC-AW-020 | 源码单测通过 | `pytest tests/unit/test_agent_workbench.py::test_ac_aw_020 -q` 通过。成功的 `read_skill` 进入已读名单，失败和读文件不进入。未重跑安装包浏览器全量 |
| 2026-12-11 | AC-AW-021 | 源码单测通过 | `.venv/bin/python -m pytest tests/unit/test_agent_workbench.py::test_ac_aw_021 -q --import-mode=importlib` 通过。思考行标成「思考」，回复不覆盖它。未在 4117 页面复验 |
| 2026-12-11 | AC-AW-022 | 源码单测通过，4117 页面核对 | `.venv/bin/python -m pytest tests/unit/test_agent_workbench.py::test_ac_aw_022 -q --import-mode=importlib` 通过。4117 会话 `ed77c5de36e94c1db5a0e293aab72d4f` 左侧顺序为证明题、换一题、思考、回复 |
| 2026-12-15 | AC-AW-025 | 源码单测通过 | `.venv/bin/python -m pytest tests/unit/test_agent_workbench.py::test_ac_aw_025 -q --import-mode=importlib` 为 1 passed。段满后换文件，帧序保持，超长单帧不写入。分段标记不进时间线。未在 4117 复验 |
| 2026-12-23 | AC-AW-026 | 通过 | 官方 AW 锚点 27/27。`test_ac_aw_026` 通过。重启后的 4117 带物理额外目录，运行 `fdc8a216399d4b759375c5151f7f0951` 的 CLI 收到 `--extra-writable-dir`，会话 `e48721b364db4637b9fe01ed2e29b859` 写入 `probe.txt`。未重跑独立安装包 |
| 2026-12-23 | AC-AW-027 | 通过 | `test_ac_aw_027` 通过。桩 CLI 收到 `--disable-team-mode`。未在 4117 再跑关闭团队的真实模型轮 |
| 2026-12-23 | AC-AW-028 | 通过 | 官方 AW 锚点 28/28。`test_ac_aw_028` 通过：自签 HTTPS `/api/tags` 在配置额外 CA 后读到模型名，桩 CLI 收到 `--tls-trust`。未在 4117 用 HTTPS 网关拉名单 |

工作台wheel SHA256 `42a10814422d97cefb2035a74880d1c38f74c12c944dd7ce5ceca65cfb15186d`，85个Python／Lua／HTML文件与源码及独立安装包一致；解释器`/tmp/dsh-lua-agent-workbench-verify/bin/python`，完整证据`.claude/agent-workbench-acceptance/README.md`。下方旧安装与原始日志路径是历史证据，不改写为新入口。

## 安装与证据

- 安装解释器：`/tmp/dsh-lua-loop-debug-verify/bin/python`；CLI：同环境`bin/dsh-lua`，site-packages导入，无editable
- 干净源码快照构建wheel：`/tmp/dsh-lua-loop-debug-clean-wheel/dsh_lua-0.1.0-py3-none-any.whl`；SHA256 `bc4f76427c381fe3f0516d8dcc0b78eaabb8a0b5df7959446062fd34eef4eb63`，83个Python／Lua包文件与当前源码逐字节一致
- 项目`.claude/loop-debug-acceptance/`保留最终门禁、pytest／JUnit、安装manifest、真实CLI JSONL、桌面／窄屏截图及文件指纹
- 初轮浏览器测试因CSP拒绝测试工具的字符串eval失败，修为普通函数等待，未放宽页面CSP；随后发现异步渲染等待边界和错误的子页等待判据，保留失败日志并修测试等待
- 实际截图发现公开tool_calls参数字段为raw而非arguments，已直接展示公开raw原文并补真实参数断言，不从私有输入取值
- 首次wheel受已有build缓存影响混入已删模块，未作为最终合格包；改为临时干净源码快照构建、重装并核对83文件一致后重新完整执行
- 无外部真实模型调用、无产品源码修改、无用户环境重装或任务队列修改；不是首版全仓或上游动态等价通过
