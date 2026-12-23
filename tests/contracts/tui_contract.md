# 验收契约：终端界面

> 功能来源：[终端界面](../../docs/features/tui.md)；设计：[D-UI-001](../../docs/designs/D-UI-001-event-driven-tui.md)
> 先运行 `feat-verify check`；通过后，在项目根目录按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后执行`python -m pytest --import-mode=importlib` 加表中 `文件::测试名`

## D-UI-006迁移状态

当前屏幕权威为[D-UI-006](../../docs/designs/D-UI-006-print-scrollback.md)。下文原122项映射和执行结果保留为历史，不能冒充新非全屏包已通过。

- 退役编号只记在功能清单「明确不做」，不进入下表，不保留旧测试
- 其余编号保留原可观测结果；几何验收改为非全屏底带或真实PTY
- 新终端语义从AC-UI-123开始，必须单独运行；真实鼠标滚轮／拖选／右键的终端人工验收不得用PTY或DummyOutput冒充

## 验收清单（未退役业务编号迁移，旧执行记录另存）

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-001 | F-UI-001 | 重开宿主并选择会话后，终端视图含上一次提交的助手文本 | 集成：写入一次对话，关闭重开，读取终端视图 | `tests/integration/test_tui_business.py` | `test_ac_ui_001` |
| AC-UI-002 | F-UI-002 | 挂起最终提交时，终端视图已显示首段预览 | 集成：假模型发送首段后卡在屏障，读取终端视图 | `tests/integration/test_tui_business.py` | `test_ac_ui_002` |
| AC-UI-003 | F-UI-003 | 同时暂停根工具与子代理时，界面为两者呈现分别可识别的运行状态 | 集成：用事件屏障保持工作进行，按稳定标识检查终端视图 | `tests/integration/test_tui_business.py` | `test_ac_ui_003` |
| AC-UI-004 | F-UI-004 | 用户取消指定轮次后，其界面显示已取消 | 集成：挂起活跃轮次，通过终端入口触发取消，等待持久终态 | `tests/integration/test_tui_business.py` | `test_ac_ui_004` |
| AC-UI-005 | F-UI-005 | 终端提交拒绝后，宿主记录同一审批请求的拒绝决定 | 集成：注入审批请求，操作终端入口，按请求标识查询决定 | `tests/integration/test_tui_business.py` | `test_ac_ui_005` |
| AC-UI-006 | F-UI-006 | 从独立 TUI 入口提交的提示词产生可见的助手回复 | 集成：启动 `dsh-lua-tui`，模拟终端输入并观察屏幕；令 CLI 启动入口一旦被调用就失败 | `tests/integration/test_tui_band.py` | `test_ac_ui_006` |

## P0补充验收

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-007 | F-UI-007 | 输入原文 | prompt_toolkit原生Buffer：中文、软折行、多行编辑后核对提交给安装后端的原文 | `tests/integration/test_tui_business.py` | `test_ac_ui_007` |
| AC-UI-008 | F-UI-007 | 粘贴不执行 | 终端bracketed paste包含多行，保持模型屏障零调用直至显式提交 | `tests/integration/test_tui_business.py` | `test_ac_ui_008` |
| AC-UI-010 | F-UI-009 | 重复提交 | 接纳屏障中连续提交，捕获模型与后端轮次只出现一次 | `tests/integration/test_tui_business.py` | `test_ac_ui_010` |
| AC-UI-011 | F-UI-009 | 拒绝保留草稿 | 安装后端拒绝输入时核对输入内容仍可编辑 | `tests/integration/test_tui_business.py` | `test_ac_ui_011` |
| AC-UI-012 | F-UI-005 | 允许结算 | 真实工具待审后在界面允许，查询同request_id结算并核对工具效果 | `tests/integration/test_tui_business.py` | `test_ac_ui_012` |
| AC-UI-013 | F-UI-005 | 过期请求 | 待审轮次取消后答复原request_id，核对无工具副作用 | `tests/integration/test_tui_business.py` | `test_ac_ui_013` |
| AC-UI-014 | F-UI-003 | 后续父轮可见 | 父首轮结束后释放子屏障，检查界面显示新父turn而非首轮结束即断流 | `tests/integration/test_tui_business.py` | `test_ac_ui_014` |
| AC-UI-015 | F-UI-010 | Job仍活跃 | 普通轮结束而后台任务保持运行，核对底栏计数与/tasks真实job_id集合，处理区已折叠 | `tests/integration/test_tui_business.py` | `test_ac_ui_015` |
| AC-UI-016 | F-UI-011 | 执行收尾 | 关闭TUI时检查活轮与资源结算后应用关闭才返回 | `tests/integration/test_tui_business.py` | `test_ac_ui_016` |
| AC-UI-017 | F-UI-011 | 清理失败 | 测试侧故障注入资源关闭失败，界面／退出状态不报告成功 | `tests/integration/test_tui_business.py` | `test_ac_ui_017` |
| AC-UI-018 | F-UI-012 | 窄屏输入 | 原生输出尺寸多次resize后核对输入可操作与内容不丢 | `tests/integration/test_tui_band.py` | `test_ac_ui_018` |
| AC-UI-019 | F-UI-012 | 控制序列隔离 | 输入模型／工具控制序列，检查屏幕投影中无可执行ANSI／OSC且原文库不改 | `tests/integration/test_tui_business.py` | `test_ac_ui_019` |
| AC-UI-020 | F-UI-001 | 历史不执行 | 无模型history profile在未闭合历史查询，检查零请求、事实未新增 | `tests/integration/test_tui_business.py` | `test_ac_ui_020` |
| AC-UI-021 | F-UI-011 | 终端恢复 | 安装命令在真实PTY交互并退出，核对termios恢复、无遗留子进程 | `tests/integration/test_tui_band.py` | `test_ac_ui_021` |

| AC-UI-022 | F-UI-001 | 历史有界分页 | 安装后端写入超过一页，界面下一页推进且重复页不重复、缓存不超过F规定上限 | `tests/integration/test_tui_business.py` | `test_ac_ui_022` |
| AC-UI-023 | F-UI-006 | 根续聊 | 界面打开已有根后提交，捕获新turn输入包含原已提交正文 | `tests/integration/test_tui_business.py` | `test_ac_ui_023` |
| AC-UI-024 | F-UI-003 | 切换隔离 | 子执行屏障中切到另一根，旧树完成不污染当前视图；切回仍读到旧树事实 | `tests/integration/test_tui_business.py` | `test_ac_ui_024` |
| AC-UI-025 | F-UI-004 | 取消范围 | 两根并发保持屏障，界面取消所选轮，另一根继续直至其屏障释放 | `tests/integration/test_tui_business.py` | `test_ac_ui_025` |
| AC-UI-026 | F-UI-011 | 信号退出 | 真实PTY活模型时发送SIGTERM，核对命令资源退出及termios恢复 | `tests/integration/test_tui_band.py` | `test_ac_ui_026` |
| AC-UI-027 | F-UI-001 | 子会话只读 | 界面选择子记录后输入不可提交，后端零新增轮次 | `tests/integration/test_tui_business.py` | `test_ac_ui_027` |

| AC-UI-028 | F-UI-006 | 基础包隔离 | 安装包子进程在导入边界拒绝prompt_toolkit，调用命令检查明确依赖提示；原嵌入与CLI导入不要求终端框架 | `tests/integration/test_tui_band.py` | `test_ac_ui_028` |

| AC-UI-029 | F-UI-005 | 确认卡重开 | 界面Esc关闭仍待决卡片后用公开快捷键重开，核对request_id未变且未隐式批准 | `tests/integration/test_tui_business.py` | `test_ac_ui_029` |

新增验收只通过F引用公开结果；所有节点均使用非可编辑安装包。UI模块官方门禁通过后才执行本模块产品节点；全仓历史失联不因此放行首版发布。

## 四区与命令入口验收映射

以下节点已由本轮团队总装实现，执行证据在末节。此处只引用功能结果，不复制命令、视觉或Pop设计；具体参数、键位与表现以功能清单为准。既有001–029编号和原义不变，视觉程序约束通过不代替用户最终观感确认。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-030 | F-UI-013 | 分区结构 | 固定尺寸启动安装TUI，读取各区边界与空闲屏幕，核对F定义的主屏组成 | `tests/integration/test_tui_band.py` | `test_ac_ui_030` |
| AC-UI-031 | F-UI-014 | 文本与命令分流 | 真实PTY分别提交普通文本和注册命令，以模型请求捕获器核对动作归属 | `tests/integration/test_tui_business.py` | `test_ac_ui_031` |
| AC-UI-032 | F-UI-014 | 未知命令拒绝 | 提交未注册命令，核对提示、保留输入及模型零请求 | `tests/integration/test_tui_business.py` | `test_ac_ui_032` |
| AC-UI-033 | F-UI-014 | 参数拒绝 | 参数化非法参数与多行命令，核对本地拒绝与无副作用 | `tests/integration/test_tui_business.py` | `test_ac_ui_033` |
| AC-UI-034 | F-UI-014 | 斜杠转义 | 真实输入转义文本，捕获模型实际收到的原文与提交次数 | `tests/integration/test_tui_business.py` | `test_ac_ui_034` |
| AC-UI-035 | F-UI-015 | 候选发现 | 输入不同命令前缀，按注册表核对候选与说明 | `tests/integration/test_tui_business.py` | `test_ac_ui_035` |
| AC-UI-036 | F-UI-015 | 补全不执行 | 移动候选并补全，核对输入和动作捕获器零调用 | `tests/integration/test_tui_business.py` | `test_ac_ui_036` |
| AC-UI-037 | F-UI-015 | 精确执行 | 从模糊候选到完整命令逐次操作，核对仅F定义的明确提交派发一次动作 | `tests/integration/test_tui_business.py` | `test_ac_ui_037` |
| AC-UI-038 | F-UI-015 | 无匹配 | 输入无匹配前缀，核对候选空态与输入保留 | `tests/integration/test_tui_business.py` | `test_ac_ui_038` |
| AC-UI-039 | F-UI-016 | 草稿恢复 | 打开、进入详情、返回Pop后核对原文与光标位置 | `tests/integration/test_tui_business.py` | `test_ac_ui_039` |
| AC-UI-041 | F-UI-016 | 关闭不控业务 | 活轮与Job保持屏障，关闭Pop后核对执行仍在途且无答复 | `tests/integration/test_tui_business.py` | `test_ac_ui_041` |
| AC-UI-042 | F-UI-016 | 异步焦点隔离 | 挂起旧Pop查询后切换视图，再释放查询，核对新焦点不被旧结果覆盖 | `tests/integration/test_tui_business.py` | `test_ac_ui_042` |
| AC-UI-043 | F-UI-016 | 待答复覆盖恢复 | 普通Pop选中后触发真实审批，完成或隐藏后核对原选择与筛选快照 | `tests/integration/test_tui_business.py` | `test_ac_ui_043` |
| AC-UI-044 | F-UI-017 | 状态上下文 | 根与子只读视图切换时核对状态区对象身份 | `tests/integration/test_tui_business.py` | `test_ac_ui_044` |
| AC-UI-045 | F-UI-017 | 焦点提示 | 逐个焦点状态读取底栏，核对仅显示该上下文的F定义提示 | `tests/integration/test_tui_business.py` | `test_ac_ui_045` |
| AC-UI-046 | F-UI-017 | 待答复可发现 | 隐藏真实审批后检查状态入口，再经命令重开同一请求 | `tests/integration/test_tui_business.py` | `test_ac_ui_046` |
| AC-UI-047 | F-UI-017 | 无来源数据不造值 | 计量事实缺省时读取状态屏幕，核对未出现假用量或进度 | `tests/integration/test_tui_business.py` | `test_ac_ui_047` |
| AC-UI-048 | F-UI-018 | 任务归属列表 | 两所有者挂起任务，经命令打开列表，按Job公开快照核对允许显示集合 | `tests/integration/test_tui_business.py` | `test_ac_ui_048` |
| AC-UI-049 | F-UI-018 | 独立输出观察 | 模型读取前在任务详情观察多次，核对随后模型读取仍保留原输出及截断事实 | `tests/integration/test_tui_business.py` | `test_ac_ui_049` |
| AC-UI-050 | F-UI-018 | 指定任务停止 | 两Job并发，确认停止其中之一，核对另一Job继续与真实停止结果 | `tests/integration/test_tui_business.py` | `test_ac_ui_050` |
| AC-UI-051 | F-UI-019 | Agent状态列表 | 父子执行屏障中经命令打开列表，与list_agents逐对象比对 | `tests/integration/test_tui_business.py` | `test_ac_ui_051` |
| AC-UI-052 | F-UI-019 | Agent详情只读 | 查看子详情并返回，捕获模型零新增请求且主输入会话未改变 | `tests/integration/test_tui_business.py` | `test_ac_ui_052` |
| AC-UI-053 | F-UI-019 | Agent目标拒绝 | 两树同名子及歧义标识参数化，核对错误未泄漏或控制别树 | `tests/integration/test_tui_business.py` | `test_ac_ui_053` |
| AC-UI-054 | F-UI-020 | 请求中心 | 生成多个真实待审请求，命令列表按request_id核对来源与选择 | `tests/integration/test_tui_business.py` | `test_ac_ui_054` |
| AC-UI-055 | F-UI-020 | 隐藏后重开 | 关闭工具确认再经命令重开，核对原request_id与未决状态不变 | `tests/integration/test_tui_business.py` | `test_ac_ui_055` |
| AC-UI-056 | F-UI-020 | 失效拒答 | 工具轮次取消后命令重开或答复原请求，核对无执行副作用 | `tests/integration/test_tui_business.py` | `test_ac_ui_056` |
| AC-UI-057 | F-UI-021 | 历史命令入口 | 从当前项目经命令打开根子列表，核对查询归属与条目 | `tests/integration/test_tui_business.py` | `test_ac_ui_057` |
| AC-UI-058 | F-UI-021 | 历史预览不执行 | 未闭合记录预览和关闭，核对模型零调用、事实未修复与原上下文恢复 | `tests/integration/test_tui_business.py` | `test_ac_ui_058` |
| AC-UI-059 | F-UI-021 | 显式继续根 | 预览后明确继续并提交，核对原根新turn保留上下文；先前只是查看时不产生该turn | `tests/integration/test_tui_business.py` | `test_ac_ui_059` |
| AC-UI-060 | F-UI-021 | 历史命令分页 | 正向多页经公开命令推进，重复页、空页和无选中记录参数化核对 | `tests/integration/test_tui_business.py` | `test_ac_ui_060` |
| AC-UI-061 | F-UI-022 | 帮助与注册一致 | 装配命令集合后打开帮助，逐条核对说明、参数与实际处理器集合 | `tests/integration/test_tui_business.py` | `test_ac_ui_061` |
| AC-UI-062 | F-UI-022 | 不可用原因 | 只读／无活会话等上下文打开帮助与候选，核对不可执行项及原因一致 | `tests/integration/test_tui_business.py` | `test_ac_ui_062` |
| AC-UI-063 | F-UI-023 | 新根命令 | 原根保持屏障，经命令准备新根，核对原根未停止及草稿保存 | `tests/integration/test_tui_business.py` | `test_ac_ui_063` |
| AC-UI-064 | F-UI-023 | 停止对象绑定 | 两根活跃，停止命令发起与切换焦点交错，核对只取消原目标轮 | `tests/integration/test_tui_business.py` | `test_ac_ui_064` |
| AC-UI-065 | F-UI-023 | 退出不打断确认 | 活轮中 `/quit` 不弹确认，直接释放资源。取消路径不再存在 | `tests/integration/test_tui_band.py` | `test_ac_ui_065` |
| AC-UI-066 | F-UI-024 | 空闲视觉 | 固定终端尺寸渲染空闲界面，检查元素边界／样式并保存与esclak同条件对照截图供人工确认 | `tests/integration/test_tui_band.py` | `test_ac_ui_066` |
| AC-UI-067 | F-UI-024 | 运行与Pop视觉 | 参数化运行、候选、任务、Agents、确认和历史屏幕，核对F中统一视觉并保存对照截图 | `tests/integration/test_tui_band.py` | `test_ac_ui_067` |
| AC-UI-068 | F-UI-024 | 窄屏视觉 | 参数化窄屏与极小尺寸。不可见的帮助确认不执行；`/quit` 在任何尺寸都直接退出 | `tests/integration/test_tui_band.py` | `test_ac_ui_068` |
| AC-UI-069 | F-UI-024 | 动画节拍 | 界面时钟可控，逐状态核对显示帧、颜色及静止行为，不改变业务事件 | `tests/integration/test_tui_band.py` | `test_ac_ui_069` |
| AC-UI-075 | F-UI-021 | 子历史不续聊 | 子记录预览后检查继续动作不可用，强行提交对应意图仍被拒绝且零新轮次 | `tests/integration/test_tui_business.py` | `test_ac_ui_075` |

视觉AC的程序断言通过只证明结构与样式约束；主会话已查看截图并要求返工参数主次及极小屏提示，最终用户观感尚未确认，视觉功能保持×。没有空测试或以旧包结果追认新设计。

## 通用AskTool验收映射

本轮D-UI-002与Lua questions服务已经交付相应协议，下列测试实际操作TUI Pop验证，不以工具审批或纯后端测试代替。旧设计阶段后端缺口记录保留在历史执行记录。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-070 | F-UI-025 | 单项回答 | 正式Lua问答提供方发单选请求，从Pop选择后核对原请求答复事实 | `tests/integration/test_tui_business.py` | `test_ac_ui_070` |
| AC-UI-071 | F-UI-025 | 多项回答 | 正式Lua问答提供方发多选请求，提交选项集合并核对schema校验结果 | `tests/integration/test_tui_business.py` | `test_ac_ui_071` |
| AC-UI-072 | F-UI-025 | 文本回答 | 正式Lua问答请求中编辑中文答案，核对原文和业务答复归属 | `tests/integration/test_tui_business.py` | `test_ac_ui_072` |
| AC-UI-073 | F-UI-025 | 问题失效 | 等待问题时取消所属轮次，再提交原答案，检查拒绝且不唤醒旧执行 | `tests/integration/test_tui_business.py` | `test_ac_ui_073` |
| AC-UI-074 | F-UI-025 | 问答与授权隔离 | 问题返回／取消／答复参数化，核对工具授权服务零调用及问题独立结算 | `tests/integration/test_tui_business.py` | `test_ac_ui_074` |

## 入场模型选择与statusline验收映射

以下节点已实现；真实计量沿D-UI-003的标准Responses成功终态、Lua公开model_output与TUI状态链验证，不以外部Clash输入或私有记录替代本地事实。模型选择和statusline以末节本轮执行证据判定。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-076 | F-UI-026 | 模型筛选 | 安装TUI真实输入不同模型前缀，核对候选、匹配数和空结果不可确认 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_076` |
| AC-UI-077 | F-UI-026 | 同名连接区分 | 配置同model不同连接的两项，选择后检查稳定候选身份及实际绑定 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_077` |
| AC-UI-078 | F-UI-026 | 确认后装配 | 入场屏障前安装模型／worker／会话创建捕获器，明确确认后才允许装配，首次文本前模型仍零请求 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_078` |
| AC-UI-080 | F-UI-026 | 无候选拒绝 | 空配置与无匹配结果参数化，检查没有自动使用首项或其他连接 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_080` |
| AC-UI-081 | F-UI-026 | 候选文件校验 | 对照F定义的字段和文件边界参数化非法输入，检查业务装配前拒绝 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_081` |
| AC-UI-082 | F-UI-026 | 显式确认保留 | 单项候选、精确意向、多匹配及不匹配意向参数化，核对都未在明确确认前进入业务 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_082` |
| AC-UI-083 | F-UI-026 | 历史绕过选择 | 清空模型／令牌配置直接打开只读项目，检查不显示执行模型选择、不启动模型 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_083` |
| AC-UI-084 | F-UI-026 | 窗口配置绑定 | 选择带窗口后缀项，对照实际网关model、Application最大窗口与statusline声明 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_084` |
| AC-UI-085 | F-UI-027 | 有效配置展示 | 输入被两条横线夹住；`[模型] · 窗口` 在底部横线下面，不写提供方。工作区可写在底部横线下面、模型行之下显示 `⏵⏵ accept edits on (shift+tab to cycle)`，默认只读不占这一行 | `tests/integration/test_tui_band.py` | `test_ac_ui_085` |
| AC-UI-086 | F-UI-027 | 底栏与Pop分层 | 打开并操作各类Pop及错误提示，核对statusline位置和主会话模型身份不被覆盖 | `tests/integration/test_tui_business.py` | `test_ac_ui_086` |
| AC-UI-087 | F-UI-027 | 底栏列宽 | 参数化中文长标签、宽字符与小尺寸，核对F规定的省略优先级和屏幕列边界 | `tests/integration/test_tui_business.py` | `test_ac_ui_087` |
| AC-UI-088 | F-UI-027 | 底栏隐私 | 测试凭据与私有字段带唯一标记，操作选择／Pop／底栏并捕获屏幕及诊断，检查标记不外泄 | `tests/integration/test_tui_business.py` | `test_ac_ui_088` |
| AC-UI-089 | F-UI-027 | 刷新无业务副作用 | 推进界面时钟及重复公开快照，检查模型／网络／外部命令捕获器没有因底栏刷新新增调用 | `tests/integration/test_tui_business.py` | `test_ac_ui_089` |
| AC-UI-090 | F-UI-028 | 用量缺失 | 模型无公开usage时底栏只留模型名和窗口，不写用量、不画假零比例条 | `tests/integration/test_tui_business.py` | `test_ac_ui_090` |
| AC-UI-091 | F-UI-028 | 窗口未声明 | 模型不带窗口声明，核对底栏不补默认容量或反推网关容量 | `tests/integration/test_tui_business.py` | `test_ac_ui_091` |
| AC-UI-092 | F-UI-028 | 计量口径 | 从真实标准Responses成功终态参数化缓存子集，核对Lua公开计量与底栏原值，没有重复相加cache | `tests/integration/test_tui_business.py` | `test_ac_ui_092` |
| AC-UI-093 | F-UI-028 | 过期计量隔离 | 挂住旧会话／轮次usage更新，切换当前视图后释放，核对当前底栏不被旧值覆盖 | `tests/integration/test_tui_business.py` | `test_ac_ui_093` |
| AC-UI-094 | F-UI-027 | 时间口径 | 底栏不写应用时长和轮次时钟。推进时钟或轮次结束后，这一行保持不变，不造时长 | `tests/integration/test_tui_business.py` | `test_ac_ui_094` |
| AC-UI-095 | F-UI-028 | 比例与警告 | 从真实标准Responses成功终态对照阈值、超限与缺失数据，核对比例条、颜色及真实原值 | `tests/integration/test_tui_business.py` | `test_ac_ui_095` |
| AC-UI-096 | F-UI-026 | 凭据引用失败 | 确认引用不存在凭据的候选，核对配置错误、零模型请求且没有回退无认证或其他账户 | `tests/integration/test_tui_model_entry.py` | `test_ac_ui_096` |

## 工具详情与文本复制验收映射

设计依据：[D-UI-004](../../docs/designs/D-UI-004-tool-details-and-copy.md)。本组补充用户反馈遗漏，不改旧编号及旧执行证据。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-097 | F-UI-029 | Bash标准输出 | 假模型驱动真实Lua Bash，核对终端投影含实际stdout | `tests/integration/test_tui_business.py` | `test_ac_ui_097` |
| AC-UI-098 | F-UI-029 | Bash标准错误 | 真实Lua Bash写stderr，核对终端投影独立标识该内容 | `tests/integration/test_tui_business.py` | `test_ac_ui_098` |
| AC-UI-099 | F-UI-029 | 非零退出码 | 真实Lua Bash以非零退出，核对终端投影含实际退出码 | `tests/integration/test_tui_business.py` | `test_ac_ui_099` |
| AC-UI-100 | F-UI-029 | 工具失败原因 | 真实文件工具读取不存在路径，核对公开错误码可见 | `tests/integration/test_tui_business.py` | `test_ac_ui_100` |
| AC-UI-101 | F-UI-029 | 命令与文件身份 | 参数化真实Bash及文件工具，核对公开命令/路径在运行与结果视图可见 | `tests/integration/test_tui_business.py` | `test_ac_ui_101` |
| AC-UI-102 | F-UI-029 | 历史详情一致 | 执行工具后关闭重开history，核对真实输出仍可见且零模型执行 | `tests/integration/test_tui_business.py` | `test_ac_ui_102` |
| AC-UI-103 | F-UI-029 | 结果截断标记 | 真实Bash生成超过展示上限内容，核对有界输出及明确截断提示 | `tests/integration/test_tui_business.py` | `test_ac_ui_103` |
| AC-UI-104 | F-UI-029 | 展示敏感隔离 | 真实Bash输出含凭据、控制序列，核对可见内容安全且公开业务原值不改 | `tests/integration/test_tui_business.py` | `test_ac_ui_104` |
| AC-UI-108 | F-UI-034 | 无选区仍取消 | 活轮Ctrl+C，核对真实取消终态且草稿保留、会话不关闭 | `tests/integration/test_tui_business.py` | `test_ac_ui_108` |

## 独立续聊入口验收映射

设计依据：[D-UI-005](../../docs/designs/D-UI-005-resume-entry.md)；旧history编号与行为保持。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-112 | F-UI-031 | 入口可发现 | 安装TUI输入前缀并打开帮助，核对注册候选、补全不执行与说明 | `tests/integration/test_tui_business.py` | `test_ac_ui_112` |
| AC-UI-113 | F-UI-031 | 根列表范围 | 真实Lua写入本项目根子及另一项目根，执行命令后按公开header比对列表仅含本项目根 | `tests/integration/test_tui_business.py` | `test_ac_ui_113` |
| AC-UI-114 | F-UI-031 | 列表明确选择 | 实际Pop方向键及Enter选中根，核对输入上下文及弹层关闭 | `tests/integration/test_tui_business.py` | `test_ac_ui_114` |
| AC-UI-115 | F-UI-031 | 指定根零执行 | 提交带根ID命令，比对模型捕获与持久事件，选择本身零模型、零新轮 | `tests/integration/test_tui_business.py` | `test_ac_ui_115` |
| AC-UI-116 | F-UI-031 | 冷恢复上下文 | 关闭写入应用后从安装TUI续聊并提交，核对同根新轮模型收到原对话 | `tests/integration/test_tui_business.py` | `test_ac_ui_116` |
| AC-UI-117 | F-UI-031 | 目标拒绝 | 参数化子／未知／跨项目ID，核对本地错误、原对象及草稿不变、模型零请求 | `tests/integration/test_tui_business.py` | `test_ac_ui_117` |
| AC-UI-118 | F-UI-031 | 只读拒绝 | 无模型history profile执行无参及带ID命令，核对可解释拒绝、零新增事实 | `tests/integration/test_tui_business.py` | `test_ac_ui_118` |
| AC-UI-119 | F-UI-031 | 返回不切换 | 实际打开列表并Esc，核对原会话、草稿、光标保持，已打印正文不重放 | `tests/integration/test_tui_business.py` | `test_ac_ui_119` |
| AC-UI-120 | F-UI-031 | 旧根不停止 | 原根模型屏障中续聊选择另一根，核对原轮保持运行且无取消事实 | `tests/integration/test_tui_business.py` | `test_ac_ui_120` |
| AC-UI-121 | F-UI-031 | 空列表 | 新项目执行无参命令，核对明确空态且没有自动建会话 | `tests/integration/test_tui_business.py` | `test_ac_ui_121` |
| AC-UI-122 | F-UI-031 | 非法参数 | 参数化多ID／非法选项／多行续聊命令，核对原文保留与模型零请求 | `tests/integration/test_tui_business.py` | `test_ac_ui_122` |

## 现行节点

入场 Ctrl+C 只提示、Esc 退出，以及聊天 Ctrl+C 只取消，由 AC-UI-129 覆盖。

| 类别 | 现行执行文件 |
|---|---|
| 业务命令／问答／工具／续聊／计量 | `tests/integration/test_tui_business.py` |
| 模型入场与配置 | `tests/integration/test_tui_model_entry.py` |
| 入口／退出／底带几何／视觉程序约束 | `tests/integration/test_tui_band.py` |
| 真实PTY／回滚／控制序列 | `tests/integration/test_tui_scrollback.py` |

上表仅为映射，不是通过记录；旧几何与选区验收手段不再适用，当前执行结果另记。

## 非全屏终端新增验收

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-123 | F-UI-034 | 不进入备用屏幕 | 真实安装入口PTY捕获从入场至退出全部输出，拒绝备用屏幕enable序列 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_123` |
| AC-UI-124 | F-UI-034 | 鼠标交给终端 | 真实PTY捕获拒绝mouse enable序列，注入鼠标字节不产生应用动作；人工滚轮／右键另记未验 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_124` |
| AC-UI-125 | F-UI-032 | 正文只追加一次 | 乱序重复事实核对打印记录唯一；真实PTY提交后再核对回滚中该正文只出现一次 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_125` |
| AC-UI-126 | F-UI-033 | 预览不污染回滚 | 屏障挂住流式预览反复刷新，再提交最终事实，核对终端回滚无预览副本且最终正文唯一 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_126` |
| AC-UI-127 | F-UI-033 | 底带高度固定 | Pop开关、长草稿与预览刷新时核对原生布局高度及回滚行不增加 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_127` |
| AC-UI-128 | F-UI-033 | 尺寸压缩 | 参数化终端高度变化，核对带高min(16,rows)与输入保持，无正文重放 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_128` |
| AC-UI-129 | F-UI-026、F-UI-034 | Ctrl+C只取消 | 真实PTY入场Ctrl+C只提示且不写OSC52，Esc退出入场；进程内活轮Ctrl+C取消并保留草稿、不关闭会话 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_129` |
| AC-UI-130 | F-UI-032 | 退出正文保留 | 真实PTY完成对话并正常／信号退出，终端模型仍保留已打印正文及termios | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_130` |
| AC-UI-131 | F-UI-034 | 无Textual路径 | 子进程导入钩子拒绝Textual，实际入场／聊天仍完成，不创建旧App | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_131` |
| AC-UI-132 | F-UI-032 | 不控制视口 | 实际终端输出无显式SU／SD、清回滚ED3或重放正文，记录宿主reflow不受应用控制 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_132` |
| AC-UI-133 | F-UI-032 | 连续续聊回滚 | 真实PTY连续15轮触发观察结束交错，核对全部提交正文单次留存且首轮进入实际scrollback | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_133` |

## 后台任务摘要分层验收

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-134 | F-UI-010 | 仅后台时处理区为空 | 注入真实形状Job快照，核对处理区不显示标题或Job明细，底栏任务计数仍存在 | `tests/integration/test_tui_business.py` | `test_ac_ui_134` |
| AC-UI-135 | F-UI-010、F-UI-017 | 前后台摘要隔离 | 同时有前台工具／Agent与后台Job时，处理区仅显示前台对象，底栏仍有后台计数 | `tests/integration/test_tui_business.py` | `test_ac_ui_135` |

## 样式格

设计见 [D-UI-008](../../docs/designs/D-UI-008-style-grid.md)。功能见 F-UI-046。真实 PTY 使用已安装的 `dsh-lua-tui`，终端模型为 100×30。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-146 | F-UI-046 | 颜色维与对齐 | 合成格子自比无差异。只改提示符前景时，差异只有该前景。横线下移后，横线不进入颜色差异，新增 `⏺` 的前景被报出 | `tests/unit/test_tui_style.py` | `test_ac_ui_146` |
| AC-UI-147 | F-UI-046 | 空闲与一条回复的颜色 | 已安装入口的真实 PTY。空闲横线前景 `#585858`，提示符 `>` 前景 `#dddddd`。提交后用户句的 `>` 背景 `#373737`、前景 `#858585`，回复 `⏺` 前景 `#dddddd`。画面没有「你」或「助手」。稳定画面自比无差异，追加正文不把横线报成前景变化 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_147` |
| AC-UI-148 | F-UI-047 | 成功后的用时行 | 已安装入口的真实 PTY。一轮成功结束后，主屏幕出现灰色 `✻ Worked for`，前景 `#858585`。该行不带方括号会话标识 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_148` |
| AC-UI-149 | F-UI-048 | 工具行与文件补丁上色 | 合成工具结果。标题是 `⏺ bash(git diff)`，名字加粗。结果首行是 `Exit code 0` 并带 `⎿`。`git diff` 的增减行不上底色。标准错误为 `#e06c75` 且无中文标题。`edit_file` 补丁的增加行背景 `#225c2b`，删除行背景 `#5f0000`。编辑补丁里的密钥被去掉 | `tests/unit/test_tui_content.py` | `test_ac_ui_149` |
| AC-UI-151 | F-UI-048 | 真实文件编辑补丁 | 已安装入口。`edit_file` 成功后主屏幕有 `⏺ edit_file(read.txt)`、`-真实`、`+改过`。补丁在事件的 `patch` 上，不在模型结果里。文件内容已改 | `tests/integration/test_tui_business.py` | `test_ac_ui_151` |
| AC-UI-152 | F-UI-048 | 工具 SGR | 合成 Bash 输出含红色 SGR、清屏和 OSC。投影保留 `\x1b[31m`，丢掉清屏和 OSC。C1 的 OSC 8 只留链接文字，不留 `8;id` 和 `8;;`。绘制后的纯文本没有 ESC，`red` 的样式含红色 | `tests/unit/test_tui_content.py` | `test_ac_ui_152` |
| AC-UI-153 | F-UI-027 | shift+tab 改权限 | 已安装入口从只读按 shift+tab。底栏出现 `⏵⏵ accept edits on`。应用、文件工具和 Shell 天花板都是 `workspace-write`。再按 tab 不改档 | `tests/integration/test_tui_band.py` | `test_ac_ui_153` |
| AC-UI-154 | F-UI-027 | 已配置底栏命令 | 已安装入口传入 `--statusline` 等价命令。底栏同时留下 `accept edits` 和命令打印的权限档 | `tests/integration/test_tui_business.py` | `test_ac_ui_154` |
| AC-UI-155 | F-UI-049 | 非初始技能附件 | 已安装入口注入非初始 `skill_listing` 后主屏幕出现 `2 skills available`。初始附件的计数不出现 | `tests/integration/test_tui_business.py` | `test_ac_ui_155` |
| AC-UI-156 | F-UI-031 | 续会话显示原模型 | 续上后状态行显示该根记下的模型，启动传输保持原模型。没有记录则状态行仍是启动模型。只读查看不改。新对话清掉会话选择。内部回归，不代替已安装入口 | `tests/unit/test_tui_commands.py` | `test_ac_ui_156` |
| AC-UI-157 | F-UI-031 | 续会话落到最新记录 | 超过一页时 `/resume` 继续读到最后一轮，状态是该轮终态。只读查看停在第一页，中间轮次仍显示运行。内部回归，不代替已安装入口 | `tests/unit/test_tui_commands.py` | `test_ac_ui_157` |
| AC-UI-158 | F-UI-050 | 记下下一次模型 | `/model` 把 provider 和模型交给 `select_model`，状态行立即显示，启动传输不变。缺少模型名拒绝。新对话清掉会话选择。内部回归，不代替已安装入口 | `tests/unit/test_tui_commands.py` | `test_ac_ui_158` |
| AC-UI-159 | F-UI-050 | 换路由才通知一次 | 旧私有 options 折成上次使用的模型。选择不同模型后追加一条换模型通知，重复调用不再追加。只改推理强度不增加用户消息。子会话拒绝选择。内部回归，不代替已安装入口 | `tests/unit/test_model_selection.lua` | `test_ac_ui_159` |
| AC-UI-160 | F-UI-051 | 空闲不顶开上区 | 没有弹出层时上区高度为 0。斜杠候选固定 9 行，换筛选词高度不变，底带不超过 16 行上界。内部回归，不代替已安装入口 | `tests/unit/test_tui_commands.py` | `test_ac_ui_160` |
| AC-UI-161 | F-UI-051 | 弹出层同高 | 只有一条的恢复会话与斜杠候选同高，不因条目少而变矮。底带不超过 16 行上界。内部回归，不代替已安装入口 | `tests/unit/test_tui_commands.py` | `test_ac_ui_161` |
| AC-UI-162 | F-UI-052 | 思考预览 | 思考摘要在底带以「思考」开头实时更新，不写成回复。提交后的正文不含这段摘要。内部回归，不代替已安装入口 | `tests/unit/test_thinking_preview.py` | `test_ac_ui_162` |
| AC-UI-163 | F-UI-053 | 执行模式收下 `--disable-team-mode`；`--project` 同时带该旗帜时退出码 2，标准错误说明只读历史不关闭团队模式，不打开界面 | 解析参数；管道启动 TUI | `tests/unit/test_tui_disable_team.py` | `test_ac_ui_163` |
| AC-UI-164 | F-UI-053 | 带该旗帜装配后，调用方覆盖把 `agent-team` 设为 `defaultEnabled` false 且 `forceDisabled` true；按该覆盖开一轮后模型请求不含四个 `team_task_*` | 读取合并后的装配，并用假模型跑一轮 | `tests/unit/test_tui_disable_team.py` | `test_ac_ui_164` |
| AC-UI-165 | F-UI-054 | 执行模式解析到 `--tls-trust`；`--project` 不因该旗帜在打开界面前失败 | 解析参数 | `tests/unit/test_tui_disable_team.py` | `test_ac_ui_165` |
| AC-UI-150 | F-UI-048 | 查看 git diff 不上色 | 已安装入口的真实 PTY。假模型调用 Bash 打印一段 unified diff。画面里 `⎿` 前景 `#858585`，增减行没有文件补丁的行底，`Exit code` 仍在 | `tests/integration/test_tui_scrollback.py` | `test_ac_ui_150` |

### 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-11 | AC-UI-162 | 源码单测通过 | `.venv/bin/python -m pytest tests/unit/test_thinking_preview.py::test_ac_ui_162 -q --import-mode=importlib` 通过。底带出现「思考」，提交正文不含摘要。未用已安装入口复验 |
| 2026-12-23 | AC-UI-163、AC-UI-164 | 通过 | 官方 UI 锚点 155/155。`pytest tests/unit/test_tui_disable_team.py` 通过。`--project` 带旗帜退出码 2。按关闭覆盖开一轮后模型请求不含四个 `team_task_*`。未跑已安装 TUI 的真实 PTY |
| 2026-12-23 | AC-UI-165 | 通过 | 官方 UI 锚点 156/156。`test_ac_ui_165` 通过。执行模式和 `--project` 都能解析 `--tls-trust`。未跑已安装 TUI 的真实 PTY |
| 2026-12-10 | AC-UI-147 | 作废 | 当时锁的是「你：」。对照 Claude 后这条可观测结果已改，那次通过不再覆盖现行 AC |
| 2026-12-10 | AC-UI-146 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_tui_style.py::test_ac_ui_146 tests/unit/test_tui_printer.py tests/unit/test_tui_statusline.py --import-mode=importlib -q` 为 9 passed |
| 2026-12-10 | AC-UI-147、AC-UI-148 | 通过 | 非可编辑 wheel SHA256 `d86567cf7e9ccea796518388718ff6d114fed84cd171653fc97f9e4a1355c952`。`/tmp/dsh-lua-verify-ui008` 上两项通过。用户底 `#373737`，回复 `⏺` 为 `#dddddd`，成功后灰色 `✻ 用时`。不复制技能附件行和 shift+tab |
| 2026-12-10 | AC-UI-149、AC-UI-150 | 通过 | 可编辑环境 `test_ac_ui_149` 通过。wheel SHA256 `5d0d4125ff86b785dd55d46c1e1832d6446069f96c82fa2eb954babd004ec2ee` 上 AC-UI-097 至 AC-UI-104、AC-UI-150、AC-UI-139、AC-UI-141 通过。`⎿` 为 `#858585`，增加行 `#225c2b`，删除行 `#7a2936` |
| 2026-12-10 | AC-UI-149、AC-UI-151 | 通过 | wheel SHA256 `9bb6c767486ae9dfc4b11021772f12dbd16181d74b10d572489b0be18cc2b57c`。`edit_file` 主屏幕有 `-真实`、`+改过`，补丁不在模型结果里，文件已改成「文件改过正文」。标准错误色和补丁上色由 `test_ac_ui_149` 覆盖 |
| 2026-12-10 | AC-UI-147 | 作废 | SHA256 `b13d2624f056e3458caf65d03fb149da5c8de03affc474e0fe415ca008ae3832` 锁的是用户底 `#3a3a3a`。现行底色改为 `#373737`，那次通过不再覆盖现行 AC |

## 装配文件与规划回执（未完成）

功能见 [终端界面](../../docs/features/tui.md) 的 F-UI-035 至 F-UI-045。设计见 [D-UI-007](../../docs/designs/D-UI-007-shared-overlay-file.md)。

将来的测试写在 `tests/e2e/test_tui_planning_e2e.py`。本轮不创建该文件，也不写空测试函数。`pyproject.toml` 的 `testpaths` 保持 `tests/integration` 与 `tests/unit`，因此下面各项不进常规`python -m pytest`。通过条件不含滚轮、拖选、右键。

手动运行：

```text
DSH_LUA_TUI_EXECUTABLE=<验证环境/bin/dsh-lua-tui> DSH_LUA_EXECUTABLE=<验证环境/bin/dsh-lua> python -m pytest tests/e2e/test_tui_planning_e2e.py --import-mode=importlib -v
```

PTY 写法沿用 `tests/integration/test_tui_scrollback.py`：`pty.openpty`、安装入口、假模型、pyte 主屏幕与回滚。假模型若收到目标驱动器排入的后续轮，只回普通结束文本。不新增产品入口，不改 todo、goal、team 插件。

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-UI-136 | F-UI-035 | 非法装配拒绝 | 安装版 `dsh-lua-tui --workspace` 加非法 `--config`，标准输入不是终端。参数化缺文件、非普通文件、超过 1 MiB、坏 JSON、重复键、未知顶层字段。退出码 2，标准错误为「装配文件必须是有效的 JSON 覆盖配置，且不超过 1 MiB」，`DSH_LUA_HOME` 无新会话，模型端口零请求 | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_136` |
| AC-UI-137 | F-UI-036 | 只认显式文件 | 工作区外的合法文件显式设置defaultEnabled=false；工作区内另放一份会把 `defaultEnabled` 设为 true 的诱饵且不被 `--config` 指向。真实 PTY、假模型。首个模型请求含 `todo_write`、`create_goal`、`get_goal`，不含四个 `team_task_*` | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_137` |
| AC-UI-138 | F-UI-037 | 历史不加载装配 | 安装版 `dsh-lua-tui --project` 同时带合法 `--config`，管道即可。退出码 2，标准错误为「只读历史不加载装配文件」，输出不出现模型选择或历史列表，`DSH_LUA_HOME` 无新会话 | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_138` |
| AC-UI-139 | F-UI-038 | 三次规划回执上屏 | 真实 PTY。人提交一句。假模型调用 `todo_write`（一条合法待办）、`create_goal`（带 `objective`）、`get_goal`（空参数）。pyte 回滚含 `⏺ todo_write`、`⏺ create_goal`、`⏺ get_goal` | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_139` |
| AC-UI-140 | F-UI-039 | 退出后正文仍在 | 接上一次提交，`/quit` 直接退出且进程码为 0。退出后的 pyte 回滚仍含那句用户正文和上述三条回执。不发送滚轮、拖选或右键 | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_140` |
| AC-UI-141 | F-UI-045 | 四个任务回执上屏 | `--config` 的 `caller_overlay` 替换 `agent-team` 且 `defaultEnabled` 为 true。人提交一句。假模型再调用 `team_task_create`、`team_task_get`、`team_task_list`，以及对返回标识的合法 `claim` 形式 `team_task_update`。回滚含这四个 `⏺ <名>`，回执正文含 `task-` | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_141` |
| AC-UI-142 | F-UI-041 | `/tasks` 没有任务编号 | 主屏幕已有含 `task-` 的任务回执后提交 `/tasks`。任务 Pop 不出现 `task-`；没有 Job 时仍是现有的没有活任务说明 | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_142` |
| AC-UI-143 | F-UI-042 | 同一数据目录只读 | TUI 写下会话并退出。从该 `DSH_LUA_HOME/projects` 取出项目与根会话，运行安装版 `dsh-lua history show`。输出含刚才的用户正文，且 CLI 不新增会话目录。TUI 进程的导入钩子拒绝 `dsh_lua.channels.cli`，CLI 进程拒绝 `dsh_lua.channels.tui`，读取仍然成功 | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_143` |
| AC-UI-144 | F-UI-043 | 没有 `/team` | 真实 PTY 打开 `/help`，再输入斜杠前缀。帮助与候选文本都不含 `/team` | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_144` |
| AC-UI-145 | F-UI-044 | 更新工具没有模式开关 | 团队已因装配文件露出后，检查模型请求里 `team_task_update` 的参数名。其中没有 `mode`、`defaultEnabled`、`team/mode` | `tests/e2e/test_tui_planning_e2e.py` | `test_ac_ui_145` |

### 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-UI-136–145 | 未执行 | 只写入契约。`tests/e2e/test_tui_planning_e2e.py` 未创建。`feat-verify check` 在测试落地前会把这些编号报为失联 |

## 后台仅底栏展示执行证据

| 项目 | 真实结果 |
|---|---|
| 范围 | D006明确Job不属于前台处理区；F010补底栏摘要，新增AC-UI-134／135，原AC-UI-015仍核对真实任务活跃及/tasks归属 |
| 红绿 | 旧安装包5项全失败；只移除work_summary中Job触发条件及明细后5项通过。根轮、工具与Agent处理摘要保持，statusline计数代码未改 |
| 完整UI | 201通过、0skip、112.59秒；`/tmp/dsh-lua-job-statusline-ui-final.log` |
| 完整内部 | 290通过及172子测试通过、0skip、55.13秒；`/tmp/dsh-lua-job-statusline-unit-final.log` |
| wheel | `/tmp/dsh-lua-job-statusline-wheel/dsh_lua-0.1.0-py3-none-any.whl`，SHA256 `2e413261e03fb089cc03c5ba0d4b72967db631a87b81d44e46ff2572440a8cfe`；全部Python／Lua源码一致 |
| 实际入口 | 用户`.venv`已安装同一非可编辑包，76个Python／Lua文件一致；相关5项通过、2.20秒，`/tmp/dsh-lua-job-statusline-user-venv.log`；已运行进程不热更新，重启生效 |
| 边界 | 不变更Job生命周期、后台执行隔离、权限或/tasks；不干预活进程，不提交推送发布，F024／034人工未验与全仓历史阻塞保留 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无终端界面或测试实现 |
| 2026-12-02 | AC-UI-001–029 | 旧切片安装包通过 | 当时UI门禁29/29后两文件29项通过、0skip、46.85秒；仅证明旧输入／历史／审批／取消行为，不代表新四区、命令、Pop或esclak视觉通过 |
| 2026-12-02 | AC-UI-030–069、075 | 设计已映射，未实现、未执行 | 本轮仅改文档；精确计划节点未实现。官方UI门禁29/75、46失联、0幽灵，失败后停止产品测试；新功能保持× |
| 2026-12-02 | AC-UI-070–074 | 后端阻塞，未实现、未执行 | 尚无通用Lua问答协议，不以工具allow／deny审批替代；编号保留、无空测试，不计通过 |
| 2026-12-02 | AC-UI-076–091、093–094、096 | 设计已映射，未实现、未执行 | 只读参考Clash后补入场选择与statusline；UI官方门禁29/96、67失联、0幽灵，失败后未运行产品测试；新增F保持× |
| 2026-12-02 | AC-UI-092、095 | 公开计量协议阻塞，未实现、未执行 | 当时传输没有稳定公开usage；不能拿Clash的statusline JSON、私有记录或字节估算代替本地事实 |
| 2026-12-02 | AC-UI-001–096 | 团队总装后主会话独立通过 | UI官方门禁96/96、0失联、0幽灵后，9个产品文件154项参数化用例全部通过、0skip、93.02秒；包含真实安装命令PTY模型入场／取消、斜杠命令、流式首帧、退出确认／取消、SIGTERM及termios恢复，原29项要求迁移到新交互仍保留 |
| 2026-12-02 | AC-UI-066–069 | 程序约束通过，最终视觉待用户确认 | 主会话逐图检查空闲／候选／审批／运行／窄屏，已返工默认大框、参数主次、小屏盲确认；截图路径见本轮交付证据，F-UI-024仍×，不冒称用户审美已通过 |
| 2026-12-03 | 现行AC-UI-001–133，退役编号未执行 | 集成197项通过，单测91项通过 | 项目`.venv`重装当前非全屏wheel后，`DSH_LUA_TUI_EXECUTABLE`指向该环境的`dsh-lua-tui`。集成117.19秒、单测11.52秒、0失败。官方UI门禁133/133。F-UI-034的滚轮、拖选、右键未做人工核验，不记通过 |
| 2026-12-10 | AC-UI-085、AC-UI-087 | 通过 | wheel SHA256 `0adc5ebccabcb21e4e60a42d435cef30fdd377a887d3b011e1754c632e02280a`。`/tmp/dsh-lua-verify-ui008` 上 AC-UI-085、086、087、088、089、094 通过。默认只读不占底栏，工作区可写为 `⏵⏵ accept edits on`，窄屏危险模式保留 `⏵⏵` |
| 2026-12-10 | AC-UI-097–099、102–104、148–150 | 通过 | wheel SHA256 `17dc874b9d144df59029490d0016216913c50abc9015a869c6f676f03b5411d5`。成功行是 `✻ Worked for`。工具块是 `Exit code`，标准输出无标题，标准错误无标题。PTY 上 diff 颜色仍在 |
| 2026-12-10 | AC-UI-019、104、149、152 | 通过 | wheel SHA256 `82eb45da77841c157c3f423a7aa1c272aaa950ee90a89e97ac2458c693b0d9cd`。工具 SGR 画成红色和真彩色。清屏与 OSC 仍丢掉。助手正文里的控制序列仍不出现 |
| 2026-12-10 | AC-UI-153 | 通过 | wheel SHA256 `d82a555a4ad6f3aaa9a4e76dba842721adba75bd79b66d5c87f253f9bf165566`。只读下 shift+tab 后底栏为 `⏵⏵ accept edits on`，应用、文件工具和 Shell 天花板都是 `workspace-write`。tab 不改档 |
| 2026-12-10 | AC-UI-089、154、155 | 通过 | wheel SHA256 `86ef914b7e210f03d778752bc6aa1ce09cd83520e04d331e883fa5c05651cde6`。未传命令时刷新不启动外部进程。传入命令后底栏同时有 `accept edits` 和命令打印的 `workspace-write`。非初始技能附件打印 `2 skills available`，初始计数不出现 |

## 新设计追溯结果

以下各行是2026-12-02 Textual全屏包的历史结论。2026-12-03打印模式的执行结果只以上一节为准。

| 新功能 | 关联新增AC | 当前结果 |
|---|---|---|
| F-UI-013 | AC-UI-030 | 本轮关联节点已通过 |
| F-UI-014 | AC-UI-031–034 | 本轮关联节点已通过 |
| F-UI-015 | AC-UI-035–038 | 本轮关联节点已通过 |
| F-UI-016 | AC-UI-039–043 | 本轮关联节点已通过 |
| F-UI-017 | AC-UI-044–047 | 本轮关联节点已通过 |
| F-UI-018 | AC-UI-048–050 | 本轮关联节点已通过 |
| F-UI-019 | AC-UI-051–053 | 本轮关联节点已通过 |
| F-UI-020 | AC-UI-054–056 | 本轮关联节点已通过 |
| F-UI-021 | AC-UI-057–060、075 | 本轮关联节点已通过 |
| F-UI-022 | AC-UI-061–062 | 本轮关联节点已通过 |
| F-UI-023 | AC-UI-063–065 | 本轮关联节点已通过 |
| F-UI-024 | AC-UI-066–069 | 程序结构／截图通过；用户最终视觉确认未取得，F保持× |
| F-UI-025 | AC-UI-070–074 | Lua独立协议与真实Pop作答已通过 |
| F-UI-026 | AC-UI-076–084、096 | 模型入场与取消零副作用已通过 |
| F-UI-027 | AC-UI-085–089、094 | statusline实际配置与布局已通过 |
| F-UI-028 | AC-UI-090–093、095 | 缺值与标准Responses真实usage公开链已通过 |

## 本轮交付证据

| 项目 | 实际证据 |
|---|---|
| wheel | `/tmp/dsh-lua-tui-delivery/dsh_lua-0.1.0-py3-none-any.whl`，非可编辑安装 |
| SHA-256 | `f728b8ff299ed84388ffcc33de42d812e0c00f6b3bf03b67d5876377cf8535cd` |
| 独立环境 | `/tmp/dsh-lua-team-verify`；Python3.13.12、lupa2.8、Textual8.2.8、Rich15.0.0，源码逐文件与wheel一致 |
| UI产品验收 | `/tmp/dsh-lua-tui-delivery-ui-final.log`：154 passed，0skip，93.02秒；每轮产品执行前官方UI门禁96/96 |
| Python内部回归 | `/tmp/dsh-lua-tui-delivery-unit-final.log`：289 passed、172 subtests passed、0skip，92.11秒；含问答答复flush失败不继续模型的新增内部验证 |
| Lua5.4回归 | `/tmp/dsh-lua-tui-delivery-lua-final.log`：12文件通过，含questions独立服务 |
| 截图 | `/tmp/dsh-lua-tui-product-screenshots/`，入场`startup-100x30.svg`、聊天`delivery-chat-100x30.svg`、命令`delivery-commands-100x30.svg`，以及运行／任务／Agents／审批／历史／窄屏各态 |
| 主会话视觉复核 | 已查看对应PNG；审批参数置顶、默认拒绝、无原生Footer／厚框，小屏显示尺寸不足且不可盲确认；最终用户确认未取得 |
| 全仓门禁 | 338项、306匹配、32历史失联、0幽灵；不放行首版发布，不删除退役编号 |
| 副作用边界 | 全程仅回环／Mock模型；不访问真实外部模型、不改参考仓库、不提交／推送／发布 |

成员报告不作为测试通过依据；以上均由主会话实际查看diff、构建产物、截图并重新运行验证。首次总验收140通过13失败，经针对性返工至最终154全部通过，失败记录保留在`/tmp/dsh-lua-team-first-ui.log`等中间日志；未以删断言、skip或空测试放行。

## 用户反馈修复执行证据

| 项目 | 实际结果与证据 |
|---|---|
| 用户复现 | `.venv/bin/dsh-lua-tui`全部11个原TUI模块与源码一致；真实Bash返回stdout／stderr／exit_code，原投影仅读value.text；实际鼠标选区Ctrl+C会误停活轮，不是用户使用了旧包 |
| 旧用例重验 | 原154项153通过1失败，`test_ac_ui_067[running]`观察到终态但视图未及时通知，单跑通过；日志`/tmp/dsh-lua-tui-feedback-ui.zvG1DL`，未将不稳定结果当全通过 |
| 红灯 | 新增验收先在旧安装包16失败、1通过、1未执行，12.22秒；系统剪贴板节点先未运行；`/tmp/dsh-lua-tui-feedback-red.log` |
| 新设计 | D-UI-004，F-UI-029／030，AC-UI-097–111；旧编号与旧执行证据保留，无空测试、skip或删断言 |
| 门禁 | 官方UI门禁111/111、0失联、0幽灵；工具／权限门禁完整，全仓353项、321匹配、32历史失联、0幽灵仍阻塞首版 |
| 最终UI产品 | 冻结非可编辑包11个产品文件172通过、0skip、121.31秒；`/tmp/dsh-lua-tui-feedback-ui-frozen.log`；包括原PTY入场／命令／信号恢复及新增真实工具、实际鼠标选区复制 |
| 最终Python内部 | 293通过及172子测试通过、0skip、60.94秒；`/tmp/dsh-lua-tui-feedback-unit-frozen.log` |
| 工具池与图片关联 | 30通过、15.14秒；`/tmp/dsh-lua-tui-feedback-tool-pool-final.log`；首次图片节点未设DSH_LUA_EXECUTABLE而入口不可见，保留真实失败，显式绑定独立安装CLI后复验，不改测试规避 |
| Lua5.4内部 | 12个文件通过；`/tmp/dsh-lua-tui-feedback-lua-final.log` |
| 用户实际环境 | 已将同一冻结wheel安装到项目`.venv`，74个Python／Lua文件与wheel一致；新增详情／复制及AC067画面共24通过、16.95秒，日志`/tmp/dsh-lua-tui-feedback-user-venv.log` |
| 关联边界回归 | 工具／权限／持久Shell／子代理92通过、105.32秒；`/tmp/dsh-lua-tui-feedback-tools-fixed.log`。首跑91过1失败TL005，未修复旧包对照同失败；探针空注册表漏移除新增tool-questions，仅补测试装配隔离，不降低原断言 |
| 系统剪贴板 | macOS实际pbcopy写入后由pbpaste读回与鼠标选区一致，条件恢复原文本；不以内部clipboard代替系统成功，其他平台未实测 |
| 最终wheel | `/tmp/dsh-lua-tui-feedback-wheel/dsh_lua-0.1.0-py3-none-any.whl`；SHA256 `ae04c623cc6e4f30cd1ca8df1f8b7082336b9738c1c11aa4cb41b0751c770a3c`；所有已打包Python／Lua源码逐字节一致 |
| 视觉 | `/tmp/dsh-lua-tui-feedback-details.svg`及PNG，主会话已查看工具命令、退出码、双通道正文；最终用户视觉确认仍未取得，F-UI-024保持× |
| 发布边界 | 本地修复与安装验收，不提交／推送／发布，不改旧任务队列，不调用外部真实模型 |

## 独立续聊入口执行证据

| 项目 | 实际结果与证据 |
|---|---|
| 追溯 | D-UI-005 → F-UI-031 → AC-UI-112–122；原/history查看／继续及子只读节点保留 |
| 红灯 | 旧安装包新增16项全部失败；`/tmp/dsh-lua-tui-resume-red.log` |
| 中间回归 | 首批16通过；命令回归96通过1失败因旧候选集合硬编码8条，改为与注册表一致并保留8行视口；额外同根参数化发现命令草稿回填，修消费命令后的状态草稿，失败记录保留 |
| 最终UI产品 | 门禁122/122后12个产品文件189通过、0skip、141.43秒；`/tmp/dsh-lua-tui-resume-ui-frozen.log`；含冷恢复原上下文、实际Pop选择、同根及跨根、子／未知／跨项目／只读拒绝、Esc与活轮边界 |
| 最终内部 | 293通过及172子测试通过、0skip、65.71秒；`/tmp/dsh-lua-tui-resume-unit-frozen.log` |
| 最终wheel | `/tmp/dsh-lua-tui-resume-wheel/dsh_lua-0.1.0-py3-none-any.whl`；SHA256 `f6986450bfbb50b72e4a072245c5cc9951ebe385f35d76946c1673384f592cac`；全部Python／Lua打包源码逐字节一致 |
| 用户入口 | 已将当前wheel非可编辑安装到`.venv`，74个Python／Lua文件与wheel一致；新续聊及原history继续／子只读19项通过、14.66秒；`/tmp/dsh-lua-tui-resume-user-venv.log` |
| 选择列表 | 主会话查看`/tmp/dsh-lua-tui-resume-final.svg`及PNG；显示首条用户输入摘要、创建时间及短ID，最新创建在前，不把长ID当用户唯一识别信息 |
| 发布边界 | 全仓364项、332匹配、32历史失联、0幽灵；不放行首版；F-UI-024仍×，无提交／推送／发布或外部真实模型调用 |

## D-UI-006当前非全屏交付证据

| 项目 | 当前真实结果 |
|---|---|
| 产品链 | 主会话按用户D006实施，prompt_toolkit非全屏固定上界16行，正文按公开session／seq区间去重追加；无Textual／备用屏幕／鼠标enable／应用剪贴板 |
| 追溯 | 退役编号移出契约后，现行锚点124/124；197个参数化用例通过 |
| 产品验收 | 最终冻结wheel在`/tmp/dsh-lua-scrollback-final`非可编辑安装，4个现行产品文件197通过、0skip、131.52秒；`/tmp/dsh-lua-scrollback-final-ui.log` |
| Python内部 | 288通过及172子测试通过、0skip、69.92秒；`/tmp/dsh-lua-scrollback-final-unit.log` |
| Lua5.4 | 12个文件通过；`/tmp/dsh-lua-scrollback-lua-final.log`；本轮未新增Lua业务 |
| 真实终端边界 | PTY从入场至退出拒绝备用屏幕enable、mouse enable、SU／SD及清回滚ED3；实际终端模型验证预览／Pop不污染回滚，提交正文退出后保留，正常及SIGTERM退出恢复原输入模式 |
| 连续续聊 | 真实PTY连续15轮，首轮已经进入实际scrollback，15条提交回复各一次；修复旧观察器结束撞新接纳导致新轮失去观察的竞态，新增AC-UI-133及内部屏障重现 |
| 回滚产物 | `/tmp/dsh-lua-scrollback-product-screen.txt`／`product-exit.txt`及`product-screen-full.svg`／PNG；主会话查看的是实际PTY屏幕内容转图，颜色未还原，不称宿主终端截图 |
| 框架依赖 | Python3.13.12、prompt-toolkit3.0.53、Rich15.0.0、lupa2.8；最终独立环境不存在Textual；pyte0.8.2仅测试依赖 |
| wheel | `/tmp/dsh-lua-scrollback-wheel/dsh_lua-0.1.0-py3-none-any.whl`；SHA256 `916127dbc5f1d06e48dd4401efbad7be64f125f80541a4e2ce19cc80d5b7764a`；全部打包Python／Lua源码逐字节一致 |
| 用户实际入口 | 已将同一冻结wheel安装到项目`.venv`，76个Python／Lua安装文件与wheel逐字节一致；真实PTY／问答／续聊／入场19项通过、28.02秒；`/tmp/dsh-lua-scrollback-user-venv.log` |
| 退役 | 只保留编号，旧测试目录已删除。编号见功能清单「明确不做」 |
| 失败与返工 | 首轮业务118过6失败，经修复只读提示、初始Pop代次、清理提示及测试前置／异步打印等待后通过；PTY发现原生后台打印上下文和cooked回显串扰，改为原生set_app与保持raw的Input资源适配；独立环境第二轮195过1失败为关闭时迟到刷新，已修复 |
| 测试误判证据 | Darwin PENDIN由独立最小PTY原样模式切换复现为内核位，不是未恢复raw；测试只屏蔽该内核瞬态位，其他termios全比对。SSE完成必须包含delta前缀；退出留存测试须等待“助手：”持久投影而非“助手预览” |
| 人工未验 | 真实终端滚轮、拖选、右键菜单及用户整体观感未取得确认；F-UI-024／034保持×。PTY证明应用放弃控制，不证明宿主菜单与用户操作已成功 |
| 发布边界 | 全仓仍有32历史失联、0幽灵，不放行首版，不提交／推送／发布，不改旧任务队列、参考仓库或调用真实外部模型 |

## 旧切片证据：不代表本次新设计

以下是上一版安装包的历史记录，后续新交互验收已在本轮证据单列；用户曾驳回上一版视觉表现，不能从旧日志反推新视觉已获确认。


- 候选包：`/tmp/dsh-lua-tui-final-wheels/dsh_lua-0.1.0-py3-none-any.whl`，SHA256 `6b6ec12dcf4769208d0de0f676aa073b94a7329c4e3355ae6a4d3d6563d3cca4`
- 独立非可编辑环境：`/tmp/dsh-lua-tui-verify`；Python3.13.12、Textual8.2.8、Rich15.0.0、lupa2.8；包从site-packages导入
- UI产品执行日志：`/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/bgwlkx68f.output`
- 内部Python回归：193项及172子测试通过，0skip，53.50秒；日志`/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/bvammz459.output`
- Lua5.4语义回归：11文件通过；日志`/private/tmp/claude-501/-Users-bole-dev-learn-dsh-lua/82ec598c-832e-4280-be64-e89e4dab0525/tasks/bfbqspwgx.output`
- 全仓官方门禁：271项、239匹配、32失联、0幽灵；保留AP／CL／PL／PS／RT／SA历史失联，不放行首版全量；UI独立模块切片不替代这些模块验收
- 参考esclak的事件隔离、列宽、滚动与终端测试思想；未迁入Python Script业务、同步线程Runner或步骤队列，未修改参考仓库
