# 验收契约：命令行

> 功能来源：[命令行](../../docs/features/cli.md)；设计：[D-CL-001](../../docs/designs/D-CL-001-standalone-streaming-cli.md)、[D-CL-002](../../docs/designs/D-CL-002-time-trace.md)、[D-CL-003](../../docs/designs/D-CL-003-image-input.md)、[D-CL-004](../../docs/designs/D-CL-004-session-cache-key.md)、[D-CL-005](../../docs/designs/D-CL-005-cache-identity.md)、[D-CL-007](../../docs/designs/D-CL-007-tls-trust.md)、[D-PM-001](../../docs/designs/D-PM-001-sandbox-presets.md)、[D-PM-004](../../docs/designs/D-PM-004-extra-writable-dirs.md)、[D-TM-003](../../docs/designs/D-TM-003-disable-team-mode.md)
> 先运行 `feat-verify check`；通过后，在项目根目录按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后执行`python -m pytest --import-mode=importlib` 加表中 `文件::测试名`。进程用例启动已安装的 `dsh-lua`；工具计时用例通过安装包嵌入后端运行真实 worker。模型请求只发往回环夹具，不需要真实凭据。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-CL-001 | F-CL-001 | 不装 TUI 的环境能用发布命令创建会话并结算一轮 | 进程：发布命令结算一轮；基础依赖不含 textual 与 prompt-toolkit，命令进程导入 TUI 渠道或这两个模块即失败 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_001` |
| AC-CL-002 | F-CL-001 | 新进程指定原会话 ID 后，模型请求包含上一轮已提交正文 | 进程：两次启动使用相同工作区和数据目录，捕获第二次模型请求 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_002` |
| AC-CL-003 | F-CL-002 | 假模型未释放终态屏障前，调用方已从真实管道读到 JSONL 预览 | 进程：假模型只发第一段，测试读到 `preview` 才放行结束 | `tests/integration/test_cli.py` | `test_ac_cl_003` |
| AC-CL-004 | F-CL-002 | 假模型未结束时，文本模式已输出首段 | 进程：管道读取 UTF-8 文本，读到首段才放行结束 | `tests/integration/test_cli.py` | `test_ac_cl_004` |
| AC-CL-005 | F-CL-003 | 运行时产生诊断时，stdout 每行仍能解析为版本化机器帧 | 进程：启用常规日志，分别读取 stdout 与 stderr 并校验帧 schema | `tests/integration/test_cli.py` | `test_ac_cl_005` |
| AC-CL-006 | F-CL-003 | 模型失败时 stdout 只有一个 `result`，且它是最后一帧 | 进程：令假模型在已接受请求后报错，读至 EOF 检查帧序列 | `tests/integration/test_cli.py` | `test_ac_cl_006` |
| AC-CL-007 | F-CL-003 | 持久事实全部输出后，成功命令以 `0` 退出 | 进程：用该轮历史核对已输出的公开事实，再检查退出码 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_007` |
| AC-CL-009 | F-CL-004 | `SIGINT` 获得取消结算时退出码为 `130` | 进程：假模型在屏障等待，确认轮次接纳后发送信号，收集结果与退出码 | `tests/integration/test_cli.py` | `test_ac_cl_009` |
| AC-CL-010 | F-CL-005 | stdin 保持打开且不发送数据时，需审批的工具仍以拒绝结算 | 进程：通过普通配置启用要求审批的只读工具，保持 stdin 不关闭，用限时读取看到拒绝 | `tests/integration/test_cli.py` | `test_ac_cl_010` |
| AC-CL-011 | F-CL-006 | 同批 Lua 调用与委派结果可按原调用 ID 关联，子工具结果带子会话来源 | 进程：用真实 Lua worker；由回环模型发出根工具与委派，再令子代理调用 Lua 工具，对照 JSONL 中的来源与调用键 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_011` |
| AC-CL-012 | F-CL-007 | 消费方停止读取且管道写满后，CLI 在写出期限和收尾预算内以 `1` 退出 | 进程：保留但不读取 stdout，在常规配置设置短写出期限，通过假模型产生大于管道容量的合法输出；不依赖终帧 | `tests/integration/test_cli.py` | `test_ac_cl_012` |
| AC-CL-013 | F-CL-008 | 带上限的模型配置只向网关发送裸模型名，并在 JSONL 报告换算后的 `max_context` | 进程：在安装版 CLI 验证环境和参数入口、单位换算与无后缀行为 | `tests/integration/test_cli.py` | `test_ac_cl_013` |
| AC-CL-014 | F-CL-008 | 非法上限在模型请求前被拒绝 | 进程：向安装版 CLI 传入非法后缀，断言退出码 2、结构化错误及网关零请求 | `tests/integration/test_cli.py` | `test_ac_cl_014` |
| AC-CL-015 | F-CL-009 | JSONL 终帧可查看已接纳轮次总耗时 | 安装版 CLI：在回环服务端记录同一轮次的请求处理区间，核对总耗时覆盖该区间 | `tests/integration/test_cli.py` | `test_ac_cl_015` |
| AC-CL-016 | F-CL-009 | 模型轨迹区分首正文等待与流结束 | 安装版 CLI：分别阻塞首正文与结束，核对模型计时覆盖两段等待 | `tests/integration/test_cli.py` | `test_ac_cl_016` |
| AC-CL-017 | F-CL-009 | 两个并行工具各有按调用 ID 关联的排队与执行时间 | 安装版嵌入：使用两个真实 worker 和可控屏障，检查计时区间重叠、结束顺序与调用关联 | `tests/integration/test_tools.py` | `test_ac_cl_017` |
| AC-CL-018 | F-CL-009 | 取消后的轨迹不伪造未派发调用的执行耗时 | 安装版嵌入：占用两个执行槽并取消轮次，检查已启动和排队未启动调用的轨迹字段 | `tests/integration/test_tools.py` | `test_ac_cl_018` |
| AC-CL-019 | F-CL-010 | 多图在 Responses 请求中保持原始字节、顺序及重复项，公开事件不含图片载荷 | 安装版 CLI：核对模型图像列表、工具往返后的图片保留与 JSONL 摘要 | `tests/integration/test_cli.py` | `test_ac_cl_019` |
| AC-CL-020 | F-CL-010 | 图片不合法时，CLI 在模型请求前拒绝 | 安装版 CLI：空文件、未知格式、超限、目录、符号链接与 FIFO 均失败，断言网关零请求 | `tests/integration/test_cli.py` | `test_ac_cl_020` |
| AC-CL-021 | F-CL-009 | 读后编辑轨迹可追溯到同一组原始会话事实 | 安装版 CLI：回环模型触发读取及编辑，逐项比对 step、seq、time、调用来源、目标和终态；轨迹不含正文 | `tests/integration/test_cli.py` | `test_ac_cl_021` |
| AC-CL-022 | F-CL-009 | 同一事实重放得到同一投影，拒绝、取消和并发不混淆来源 | 安装版嵌入：重放原始事件生成轨迹，验证跨轮次序号、并发结果及未启动阶段，关闭观察不改变投影 | `tests/integration/test_tools.py` | `test_ac_cl_022` |
| AC-CL-023 | F-CL-011 | `--max-steps 1` 时工具调用不得进入下一批，非法 `DSH_MAX_STEPS` 在请求前拒绝 | 安装版 CLI：回环模型第一步返回工具调用，断言 `model_step_limit` 且仅一次请求；环境 `0` 退出码 2 | `tests/integration/test_cli.py` | `test_ac_cl_023` |
| AC-CL-024 | F-CL-012 | 默认并发、环境单槽及参数覆盖具有可观测调度差异，参数可覆盖非法环境值 | 安装版 CLI 与回环 SSE：双调用分别使用默认、环境 1、环境 1 加参数 2、非法环境加参数 2，检查第二项启动与第一项结算的事件顺序及成功终帧 | `tests/integration/test_cli.py` | `test_ac_cl_024` |
| AC-CL-025 | F-CL-012 | 非法环境以结构化错误退出 2；非法参数语法只写 stderr，网关均零请求 | 安装版 CLI：环境零、负数、小数、空值及文本核对 invalid_max_parallel_tool_calls；非法参数核对退出 2 与 stderr，所有情况零请求 | `tests/integration/test_cli.py` | `test_ac_cl_025` |
| AC-CL-026 | F-CL-012 | Responses 一次返回 11 调用时，真实工具全部执行并原序回传模型 | 安装版 CLI 与回环 SSE：真实读取 11 个文件，核对后续请求的 call_id／正文和 11 个公开结果 | `tests/integration/test_cli.py` | `test_ac_cl_026` |
| AC-CL-027 | F-CL-004、F-CL-013 | 父首轮已结束且子仍运行时SIGINT仍能停止本请求树，清理后唯一result并退出130 | 真实CLI：父先返回正文、子模型保持屏障，信号后验证子取消及全部清理，不能因只取消已结束父turn而泄漏子；持久顺序另归TASK-011 | `tests/integration/test_cli.py` | `test_ac_cl_027` |
| AC-CL-028 | F-CL-013 | 子完成通知触发父后续turn，最终result在整树稳定后且只出现一次 | 真实CLI回环模型：先断言父已收到启动回执并继续，再结束子，检查通知来源、父新turn及最终文本；不在首父turn终态退出 | `tests/integration/test_cli.py` | `test_ac_cl_028` |
| AC-CL-029 | F-CL-013 | 文本不拼接子原始正文，多父turn预览按独立stream处理 | 真实CLI：子正文放独特标记，父前后turn使用不同流，核对stdout只有根正文且后续完整；JSONL保留子来源事实 | `tests/integration/test_cli.py` | `test_ac_cl_029` |

## 历史与导出验收

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-CL-030 | F-CL-014 | 模型配置缺省或无效时，history仍能读取已登记根子记录且不请求模型 | 安装版独立CLI：先运行父子任务，再清空／污染模型环境执行history list/show和树查询；与同水位嵌入查询逐条比对来源、派发原文及工具事实，网关零请求 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_030` |
| AC-CL-031 | F-CL-014 | 历史JSONL只返回单个结果对象，不伪造新轮次接纳或预览 | 真实CLI管道：查询根／子／树，逐行解析版本、kind与结果；无模型／worker执行及历史新增事件 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_031` |
| AC-CL-032 | F-CL-015 | 成功export返回已发布目录，清单与同水位根子日志和附件逐项一致 | 安装版CLI：显式指定项目、根ID与字节上限，核对退出0、结果路径及manifest；与公开查询和对象读取比对，不从stdout反造导出文件 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_032` |
| AC-CL-033 | F-CL-015 | 导出失败或发布结果未知时CLI非零退出，不输出成功结果 | 安装版CLI：分别触发总量超限、附件损坏和发布后确认失败，检查唯一结果及stderr、退出码1和原件状态，保留结果未知事实 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_033` |
| AC-CL-034 | F-CL-001 | 持久run的接纳与末帧结果携带同一真实project_id | 安装版CLI：记录成功run的原始帧，按结果project_id从新进程查到该session，核对项目绑定与session归属一致 | `tests/integration/test_cli_persistence.py` | `test_ac_cl_034` |
| AC-CL-035 | F-CL-016 | 无效配置拒绝 | 安装版CLI参数化：用未知字段、非法JSON、重复键、非法插件／工具策略／覆盖及FIFO，核对F定义的启动拒绝；保留退出2、唯一失败result、网关零请求与有界结束断言 | `tests/integration/test_cli_configuration.py` | `test_ac_cl_035` |
| AC-CL-036 | F-CL-016 | 覆盖优先级 | 安装版CLI参数化：对同一工具配置相反的两层策略，核对模型收到的该调用结果是否符合F定义的最终策略 | `tests/integration/test_cli_configuration.py` | `test_ac_cl_036` |
| AC-CL-037 | F-CL-016 | 文件权限保护 | 安装版CLI参数化：显式只读权限下配置放行写工具，检查调用结果与磁盘副作用；两组相反的读取策略均作为输入，不对读取结果断言 | `tests/integration/test_cli_configuration.py` | `test_ac_cl_037` |
| AC-CL-038 | F-CL-017 | 对话请求的缓存键等于会话标识，压缩键分开，非法或缺省标识不出现 | 直接构造 Responses 请求体与请求头 | `tests/unit/test_model_http.py` | `test_ac_cl_038` |
| AC-CL-039 | F-CL-018 | 同轮回传首次路由状态，新轮、子会话、压缩隔离；非法状态拒绝且不进入正文、事件 | 模拟HTTP响应头并交错执行多轮请求，核对实际出站头与公开结果 | `tests/unit/test_model_http.py` | `test_ac_cl_039` |
| AC-CL-040 | F-CL-019 | 成功步骤的公开身份等于这次请求的键哈希和前缀哈希，路由状态与出站头一致；用量缓存读数不变，身份里没有原文 | 回环 Responses 跑一轮，并交错同轮传输核对布尔值 | `tests/unit/test_model_usage.py` | `test_ac_cl_040` |
| AC-CL-041 | F-CL-020 | 带 `--reply-fd` 时，待审请求先出现在 stdout，允许一行写入后工具才读到文件 | 真实 CLI 与回环模型：审批帧刷出后写入 allow，核对决议与文件正文 | `tests/integration/test_cli.py` | `test_ac_cl_041` |
| AC-CL-042 | F-CL-020 | 没有答复管道时，提问被作废且进程结束，不读 stdin | 真实 CLI 与回环模型：模型调用 ask_user，stdin 不写字节，核对作废与退出 | `tests/integration/test_cli.py` | `test_ac_cl_042` |
| AC-CL-043 | F-CL-021 | `history list` 返回该会话的输入标题，项目标识与目录名不变 | 可编辑 CLI：先写入一条输入，再 `history list` 核对标题和项目标识 | `tests/integration/test_cli.py` | `test_ac_cl_043` |
| AC-CL-044 | F-CL-022 | 思考摘要按增量单独流出，不进入正文，也不包含密文 | 宿主流：请求带 `summary=auto`，摘要增量与正文分开，密文不出现在流出文本 | `tests/unit/test_model_http.py` | `test_ac_cl_044` |
| AC-CL-045 | F-CL-023 | 重复的 `--extra-writable-dir` 被收成数组；非法目录在模型请求前拒绝 | 解析参数，并用非法目录打开应用 | `tests/unit/test_sandbox.py` | `test_ac_cl_045` |
| AC-CL-046 | F-CL-024 | `run --disable-team-mode` 后模型请求不含四个 `team_task_*`；已存开启的会话续跑同样不含，并写下关闭 | 可编辑 CLI 与回环模型：新会话和续跑各看一次工具名单 | `tests/integration/test_cli_planning_tools.py` | `test_ac_cl_046` |
| AC-CL-047 | F-CL-025 | 省略配置时 `verify` 为真；给出额外 CA 后上下文仍含默认证书且能校验该自签服务；`--tls-trust` 覆盖环境；缺失路径得到 `invalid_tls_trust` | 构造默认与追加上下文，并对本机自签 HTTPS 发请求 | `tests/unit/test_model_http.py` | `test_ac_cl_047` |

AC-CL-011沿用创建call_id与来源关联的原目标；委派原调用结果只含启动回执，完成通知另带run_id／子来源，不改写旧结果。

## 退役清单

编号只增不减、不复用；原要求由Git追溯，退役不计通过。

| 退役标号 | 退役原因 |
|---|---|
| AC-CL-008 | 异步协议重构，根turn不再等待子终态；请求树收尾由AC-CL-027验证 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无发布命令及测试锚点 |
| 2026-11-25 | AC-CL-003–006、AC-CL-009、AC-CL-012 | 单任务切片通过 | 安装版 `dsh-lua` 子进程与回环 SSE；真实 stdout 管道验证首帧、失败末帧、中断及写超时 |
| 2026-11-25 | AC-CL-001–002、AC-CL-007–008、AC-CL-010–011 | 未执行 | 缺基础包验收、跨进程存储、父子轮次及工具契约；全量门禁不放行 |
| 2026-11-25 | AC-CL-013–014 | 切片通过 | 安装版 CLI 与回环网关验证后缀换算、参数覆盖、无后缀行为及非法配置零请求 |
| 2026-11-26 | AC-CL-015–018 | 切片通过 | 安装版 CLI 验证模型等待与轮次计时；两个真实 Lua worker 验证重叠与取消；相关回归 50 项、12 个子测试通过，五组 Lua 回归通过；首版全量门禁仍有 61 项锚点缺失 |
| 2026-11-26 | AC-CL-019–020 | 切片通过 | 两种协议验证原图字节、工具往返保留及公开摘要；无效图片零请求。相关安装包回归 52 项、12 个子测试通过 |
| 2026-11-26 | 参考图网页 E2E | 真实网关通过 | 图片 SHA-256 摘要随两次模型输入保留；模型识别双面板、淡紫配色与选中状态，通过工具创建网页。离线浏览器验证增删、完成、过滤、刷新存储与桌面／手机无水平溢出；不宣称像素级相似度 |
| 2026-11-26 | AC-CL-019–020 多图 | 切片通过 | 顺序与重复项、数量／总量、两种协议及零载荷公开验证；相关安装包回归 58 项、12 个子测试通过 |
| 2026-11-26 | AC-CL-015–018、AC-CL-021–022 事实轨迹 | 切片通过 | 会话时间／seq、来源关系、纯投影重放、并发取消和隐私通过。安装版回归 60 项、12 个子测试；五组 Lua 回归与双端文本对照通过。真实模型先读后编辑保留 27 项原始事实，未改旧轨迹 |
| 2026-11-27 | AC-CL-023 | 切片通过 | 安装版 CLI：`--max-steps 1` 工具调用不得进入下一批，`DSH_MAX_STEPS=0` 退出码 2。全量 CLI 套件当时 20 项通过 |
| 2026-11-27 | AC-CL-024–026 | 旧安装红测复现 | `/tmp/dsh-lua-verify` 实跑：旧 CLI 不识别参数、环境 0 仍请求模型、11 调用被旧 8 上限拒绝；3 项均失败，不计通过 |
| 2026-11-27 | AC-CL-024–026 | 安装包切片通过 | 主代理独立运行真实 CLI 管道和回环 Responses，核对环境单槽、参数覆盖的事件顺序、非法配置零请求及 11 调用原序往返。完整回归 117 项、41 子测试通过，包含上游实际发布入口单轮文本对照；55 个已实现 AC 匹配，首版全量 116 项仍缺 61，不宣称首版发布通过 |
| 2026-11-27 | AC-CL-008 | 文档退役，非通过 | 原轮次终态强制晚于子终态与异步语义不符，原编号保留，027承接请求树中断 |
| 2026-11-30 | AC-CL-030–034 | 未执行 | 无对应测试锚点，未运行产品验收 |
| 2026-12-02 | AC-CL-001／002／005–007／009–011／027／030–036 | 阻塞，未执行 | 当前锚点已存在，新增010与035–036；官方全量247项匹配209、38失联、0幽灵，CL匹配35/36、退役008失联。未绕过门禁运行产品节点；配置与帧内部单测不计产品通过，详见[TUI前核验](../../docs/upstream/tui-readiness.md) |
| 2026-12-02 | AC-CL-036 | 职责拆分后阻塞，未执行 | 保留原编号及覆盖优先级要求，原文件权限保护断言迁至新037，未删原场景；本轮CL／PM门禁48/49匹配、退役008失联，停止产品执行 |
| 2026-12-02 | AC-CL-037 | 阻塞，未执行 | 承接原036的写拒绝及文件不存在要求，两组原覆盖输入均保留，并显式配置允许写工具；可收集2个参数化节点，不计动态通过 |
| 2026-11-27 | AC-CL-027–029 | 安装包真实管道通过，优菈Pass | 父已idle时SIGINT仍停止子并退出130；子通知唤醒父新turn，唯一末帧result；文本无子原始正文且预览跨turn重置。171项、41子测试完整回归含双端实际文本入口，另有本地spawn动态双端4请求证据；旧退役008、持久条款和首版63失联不计通过 |

## 2026-12-03授权简化退役后的安装版验收

用户明确授权两列退役清单、同因合并及Git追溯；官方脚本仅排除清单中的旧编号，不计退役通过。CL／PM／PS／AP／SA现行125/125、0失联、0幽灵、退出0后，重新构建并安装wheel[cli]，再执行全部30个AC共42个参数化节点，42通过、0skip、56.68秒。旧阻塞与诊断记录保留，不追认通过。

解释器`/tmp/dsh-lua-task018-authorized-verify/bin/python`；非可编辑安装，76个Python／Lua文件与wheel及源码一致，无TUI框架。wheel SHA256 `b9c117429a574cfde4ac8f0414305a467971448b8e5289dba84bc475521f2781`。原始命令、前置门禁、JUnit和时序／指纹核验见项目`.claude/task018-authorized-acceptance/`。

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-12-03 | AC-CL-010 | 安装版通过 | `tests/integration/test_cli.py::test_ac_cl_010`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-027 | 安装版通过 | `tests/integration/test_cli.py::test_ac_cl_027`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-005 | 安装版通过 | `tests/integration/test_cli.py::test_ac_cl_005`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-006 | 安装版通过 | `tests/integration/test_cli.py::test_ac_cl_006`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-009 | 安装版通过 | `tests/integration/test_cli.py::test_ac_cl_009`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-030 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_030`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-031 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_031`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-032 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_032`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-033 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_033`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-001 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_001`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-002 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_002`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-007 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_007`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-011 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_011`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-034 | 安装版通过 | `tests/integration/test_cli_persistence.py::test_ac_cl_034`：1项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-035 | 安装版通过 | `tests/integration/test_cli_configuration.py::test_ac_cl_035`：11项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-036 | 安装版通过 | `tests/integration/test_cli_configuration.py::test_ac_cl_036`：2项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-03 | AC-CL-037 | 安装版通过 | `tests/integration/test_cli_configuration.py::test_ac_cl_037`：2项PASSED、0skip；合法门禁后执行，见`product.log`／`product.xml` |
| 2026-12-08 | AC-CL-038 | 源码单测通过 | `PYTHONPATH=src .venv/bin/python -c 'import tests.unit.test_model_http as t; t.test_ac_cl_038()'` 输出 `ac_cl_038 ok`。未重跑安装包 CLI |
| 2026-12-09 | AC-CL-040 | 源码单测通过 | 可编辑安装后 `pytest tests/unit/test_model_usage.py::test_ac_cl_040 tests/unit/test_model_http.py -q` 通过。公开步骤的键哈希、前缀哈希与这次请求一致，首轮路由为无，缓存读数仍是 20。未重跑安装包 CLI |
| 2026-12-09 | AC-CL-041 | 可编辑安装通过 | `DSH_LUA_EXECUTABLE=.venv/bin/dsh-lua pytest tests/integration/test_cli.py::test_ac_cl_041 -q` 通过。待审帧先于 allow 出现，决议为 allow，文件正文进入工具结果。未重跑独立安装包 |
| 2026-12-09 | AC-CL-042 | 可编辑安装通过 | 同命令 `test_ac_cl_042` 通过。无 `--reply-fd` 时提问状态为 expired，进程退出码 0，stdin 未写字节。未重跑独立安装包 |
| 2026-12-09 | AC-CL-043 | 可编辑安装通过 | `DSH_LUA_EXECUTABLE=.venv/bin/dsh-lua pytest tests/integration/test_cli.py::test_ac_cl_043 -q` 通过。`history list` 带出输入标题，项目标识与目录名不变。未重跑独立安装包 |
| 2026-12-11 | AC-CL-044 | 源码单测通过 | `.venv/bin/python -m pytest tests/unit/test_model_http.py::ModelHTTPTest::test_ac_cl_044 -q --import-mode=importlib` 通过。摘要增量与正文分开，密文不在流出文本。未重跑独立安装包 |
| 2026-12-22 | AC-CL-045 | 通过 | 官方 CL 锚点 44/44。可编辑环境解析重复参数得到两项；缺失目录打开应用得到 `invalid_writable_root`。未重跑安装包 CLI |
| 2026-12-22 | AC-CL-045 | 通过 | 旗帜改为 `--extra-writable-dir` 后重跑。官方 CL 锚点 44/44。`pytest tests/unit/test_sandbox.py tests/unit/test_chat_web.py` 30 通过。`dsh-lua run --help` 只列出新旗帜。未重跑安装包 CLI |
| 2026-12-23 | AC-CL-046 | 通过 | 官方 CL 锚点 45/45。可编辑 CLI `tests/integration/test_cli_planning_tools.py` 4 通过。`--disable-team-mode` 新会话不含四工具；已存开启会话续跑不含四工具并写下关闭。未重跑独立安装包 |
| 2026-12-23 | AC-CL-047 | 通过 | 官方 CL 锚点 46/46。`test_ac_cl_047` 通过：省略时 `verify` 为真；追加 CA 后仍含默认证书并能访问自签 HTTPS；`--tls-trust` 覆盖无效环境。缺失路径 CLI 退出 2。未重跑独立安装包 CLI |
