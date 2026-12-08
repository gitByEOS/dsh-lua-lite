# 验收契约：Agent工作台

功能来源：[Agent工作台](../../docs/features/agent-workbench.md)；设计：[D-AW-001](../../docs/designs/D-AW-001-agent-workbench.md)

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

工作台wheel SHA256 `42a10814422d97cefb2035a74880d1c38f74c12c944dd7ce5ceca65cfb15186d`，85个Python／Lua／HTML文件与源码及独立安装包一致；解释器`/tmp/dsh-lua-agent-workbench-verify/bin/python`，完整证据`.claude/agent-workbench-acceptance/README.md`。下方旧安装与原始日志路径是历史证据，不改写为新入口。

## 安装与证据

- 安装解释器：`/tmp/dsh-lua-loop-debug-verify/bin/python`；CLI：同环境`bin/dsh-lua`，site-packages导入，无editable
- 干净源码快照构建wheel：`/tmp/dsh-lua-loop-debug-clean-wheel/dsh_lua-0.1.0-py3-none-any.whl`；SHA256 `bc4f76427c381fe3f0516d8dcc0b78eaabb8a0b5df7959446062fd34eef4eb63`，83个Python／Lua包文件与当前源码逐字节一致
- 项目`.claude/loop-debug-acceptance/`保留最终门禁、pytest／JUnit、安装manifest、真实CLI JSONL、桌面／窄屏截图及文件指纹
- 初轮浏览器测试因CSP拒绝测试工具的字符串eval失败，修为普通函数等待，未放宽页面CSP；随后发现异步渲染等待边界和错误的子页等待判据，保留失败日志并修测试等待
- 实际截图发现公开tool_calls参数字段为raw而非arguments，已直接展示公开raw原文并补真实参数断言，不从私有输入取值
- 首次wheel受已有build缓存影响混入已删模块，未作为最终合格包；改为临时干净源码快照构建、重装并核对83文件一致后重新完整执行
- 无外部真实模型调用、无产品源码修改、无用户环境重装或任务队列修改；不是首版全仓或上游动态等价通过
