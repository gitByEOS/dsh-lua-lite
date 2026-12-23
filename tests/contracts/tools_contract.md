# 验收契约：并行工具

> 功能来源：[并行工具](../../docs/features/tools.md)；设计：[D-TL-001](../../docs/designs/D-TL-001-parallel-tools.md)、[D-TL-002](../../docs/designs/D-TL-002-error-code.md)、[D-TL-003](../../docs/designs/D-TL-003-workspace-search.md)、[D-TL-007](../../docs/designs/D-TL-007-agent-instructions.md)
> 先运行 `feat-verify check`；通过后，在项目根目录按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后执行`python -m pytest --import-mode=importlib` 加表中 `文件::测试名`

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-TL-001 | F-TL-001 | 调用甲尚未结算时，已观察到同插件调用乙进入能力执行器 | 集成：用两个真实 Lua worker；在执行器中挂起甲，等待乙到达屏障；超时只判失败，不以时长推断并行 | `tests/integration/test_tools.py` | `test_ac_tl_001` |
| AC-TL-002 | F-TL-002 | 强制乙先结算后，下一次模型请求仍按甲、乙排列工具结果 | 集成：用可控屏障强制完成顺序，检查假模型收到的工具调用 ID 顺序 | `tests/integration/test_tools.py` | `test_ac_tl_002` |
| AC-TL-003 | F-TL-003 | 释放被占 worker 后，已取消的排队调用没有启动 | 集成：占满 worker 并等待排队确认，取消所属轮次，释放 worker 后检查执行入口记录 | `tests/integration/test_tools.py` | `test_ac_tl_003` |
| AC-TL-004 | F-TL-004 | 取消结算后送达迟到结果，调用在持久日志仍只有一个终态 | 集成：挂起活跃调用，触发取消，再从测试 worker 传送迟到结果，按调用 ID 计数 | `tests/integration/test_tools.py` | `test_ac_tl_004` |
| AC-TL-005 | F-TL-005 | 安装版后端可按名发现注册声明，拒绝同域重名并返回有序独立副本 | 用安装版 wheel 装配 Lua 探针；写入原声明及查询结果后再次查询，核对副本和重名错误 | `tests/integration/test_tools.py` | `test_ac_tl_005` |
| AC-TL-006 | F-TL-005 | 隔离域不回落到根域，同名工具可各自注册 | 真实 Lua 5.4：为隔离域装配独立注册服务，与根域注册同名工具并核对可见范围 | `tests/integration/test_tools.py` | `test_ac_tl_006` |
| AC-TL-007 | F-TL-006 | 撤销、激活失败和退场的注册不再可发现 | 真实 Lua 5.4：在启动、失败回收和挂起的清理过程中查询注册表，验证幂等撤销及重注册 | `tests/integration/test_tools.py` | `test_ac_tl_007` |
| AC-TL-008 | F-TL-007 | 模型收到完整 UTF-8 正文与精确 SHA-256，工具列表不含 `preview_text` | 安装版嵌入与真实 worker：读取较长 Unicode 文件，核对模型收到的原文、摘要、零字节文件、只读范围，以及工具列表没有 `preview_text` | `tests/integration/test_tools.py` | `test_ac_tl_008` |
| AC-TL-009 | F-TL-008 | 先读后编辑仅替换唯一原文并原子保存 | 安装版嵌入与真实 worker：按读取摘要编辑已有文件，核对新内容、摘要、权限保留和无暂存残留 | `tests/integration/test_tools.py` | `test_ac_tl_009` |
| AC-TL-010 | F-TL-008 | 无匹配、重复匹配、旧摘要和只读编辑不改原文件 | 安装版 worker：逐项注入失败条件及路径／链接对象，比较编辑前后字节 | `tests/integration/test_tools.py` | `test_ac_tl_010` |
| AC-TL-011 | F-TL-008 | 同应用并发编辑及可检测外部变化不覆盖新内容 | 安装版 worker：两个相同摘要编辑并发、读取后外部改写或替换 inode，核对仅一次提交或冲突拒绝 | `tests/integration/test_tools.py` | `test_ac_tl_011` |
| AC-TL-012 | F-TL-009 | 下一次 Responses 请求实际包含 read_image 结果图像 | 安装版 CLI：真实 worker 读取图片，核对 call_id、原图字节、公开摘要与后续模型输入 | `tests/integration/test_cli.py` | `test_ac_tl_012` |
| AC-TL-013 | F-TL-009 | 路径、链接、格式或轮次预算拒绝时不传图像载荷 | 安装版 worker：拒绝越界对象及无效图片；轮次超限不交付图像，不混入其他实例 | `tests/integration/test_tools.py` | `test_ac_tl_013` |
| AC-TL-014 | F-TL-010 | 默认 10 项均到能力屏障，放行一项后第 11 项立即推进且复用原 PID | 安装版真实 worker：占满 10 槽，只释放一项，等待第 11 项到达；核对 PID 数与模型结果原序 | `tests/integration/test_tool_pool.py` | `test_ac_tl_014` |
| AC-TL-015 | F-TL-010 | 容量 1 时不并行启动第二项，释放后继续完成 | 安装版真实 worker：单槽双调用屏障，核对单 PID 与结果顺序 | `tests/integration/test_tool_pool.py` | `test_ac_tl_015` |
| AC-TL-016 | F-TL-010 | 写入前排空读取，写结算后才启动后续读取 | 安装版真实 worker：读取、写入、读取三段各有独立屏障，检查执行入口及文件内容 | `tests/integration/test_tool_pool.py` | `test_ac_tl_016` |
| AC-TL-017 | F-TL-011 | 同 PID 跨调用常驻，Lua 局部状态及 require 缓存不跨调用；异步关闭幂等回收 | 安装版真实 worker：单槽连续调用含局部计数与依赖模块计数，检查每次均为 1、关闭前后进程和根 FD | `tests/integration/test_tool_pool.py` | `test_ac_tl_017` |
| AC-TL-018 | F-TL-012 | 两应用模块快照独立，修改原映射不改变已打开应用 | 安装版嵌入：同一源码映射装配两应用，修改后交错调用，核对各自代际返回值 | `tests/integration/test_tool_pool.py` | `test_ac_tl_018` |
| AC-TL-019 | F-TL-013 | 取消一轮不杀死另一轮的在途 worker | 安装版嵌入：两轮占不同 PID，挂起能力后取消一轮，检查被取消 PID 回收、另一 PID 存活并成功结算 | `tests/integration/test_tool_pool.py` | `test_ac_tl_019` |
| AC-TL-020 | F-TL-013 | worker 单槽无自等死锁；两 worker 共用独立能力单槽，编辑替换也受限流 | 安装版真实 worker：先单槽读后编辑，再双 worker 挤占能力槽 1 的屏障，检查排队、峰值及 read／replace 均持有能力许可 | `tests/integration/test_tool_pool.py` | `test_ac_tl_020` |
| AC-TL-021 | F-TL-014 | 64 调用可完成，65 调用在派发前整批拒绝 | 安装版嵌入：参数化真实文件 worker，核对调用数量、原序回传及超限零派发 | `tests/integration/test_tool_pool.py` | `test_ac_tl_021` |
| AC-TL-022 | F-TL-014 | 批末重复 ID 不造成前项提前执行 | 安装版嵌入：首尾 ID 重复，核对 invalid_tool_call 与零派发 | `tests/integration/test_tool_pool.py` | `test_ac_tl_022` |
| AC-TL-023 | F-TL-014 | 非正整数、布尔、非整数或超过有符号 64 位的容量在资源创建前拒绝 | 安装版公开应用与宿主：非法容量配不存在的工作区，核对 invalid_max_parallel_tool_calls 优先返回 | `tests/integration/test_tool_pool.py` | `test_ac_tl_023` |
| AC-TL-024 | F-TL-014 | 非映射、路径式模块、非法标识符及非 UTF-8／空源码被拒绝 | 安装版公开应用与宿主：逐项注入非法模块，核对 invalid_tool_modules | `tests/integration/test_tool_pool.py` | `test_ac_tl_024` |
| AC-TL-025 | F-TL-012 | 默认策略拒绝自定义计算工具；显式授权后可计算，但不能取得文件能力 | 安装版嵌入与真实 worker：注册 compute 模块，核对默认拒绝、自定义许可的计算值及文件请求拒绝 | `tests/integration/test_tool_pool.py` | `test_ac_tl_025` |

## 控制工具排他屏障

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-TL-026 | F-TL-015 | 排他声明形成前后屏障，独立计算仍并发，声明不能扩大写入并发 | 安装版嵌入与有界屏障：挂起前项、消息送达和后项，检查先结算再推进、原序结果；Lua注册校验非法声明 | `tests/integration/test_subagent_delivery.py` | `test_ac_tl_026` |
| AC-TL-027 | F-TL-016 | 子目录相对路径读到原文与摘要；越界、隐藏、链接被拒绝 | 安装版 worker：写入子目录文本后读取，再逐项注入越界与链接路径 | `tests/integration/test_tools.py` | `test_ac_tl_027` |
| AC-TL-028 | F-TL-017 | 同一相对路径可新建、编辑和读图；父目录不存在、绝对路径、`..`、隐藏段和符号链接被拒绝 | 工作区 worker：在已有子目录写入、改写和读取图片，再注入拒绝路径 | `tests/integration/test_tools.py` | `test_ac_tl_028` |
| AC-TL-029 | F-TL-018 | 工具宿主失败时结果码等于 `ApplicationError.code`；未知异常为 `host_operation_failed` 加类名且不含异常文本 | 嵌入应用：一次已知错误和一次带密钥文本的未知异常，核对返回码、类名和文本缺失 | `tests/unit/test_application.py` | `test_ac_tl_029` |
| AC-TL-030 | F-TL-019 | `glob` 列出工作区内匹配的普通文件；隐藏段、符号链接和 `..` 不出现。`docs/**` 含嵌套文件，`path` 为 `.` 时从根查找 | 工作区 worker：写入嵌套文件、隐藏文件和指向区外的符号链接后，用 `docs/**` 与 `path=.` 列出 | `tests/integration/test_tools.py` | `test_ac_tl_030` |
| AC-TL-031 | F-TL-019 | `grep` 返回匹配行的路径、行号和文本；符号链接另一侧的文本不出现 | 工作区 worker：在已有文本上查找一行，并确认区外符号链接内容不在结果里 | `tests/integration/test_tools.py` | `test_ac_tl_031` |
| AC-TL-032 | F-TL-019 | 只读会话里模型调用 `glob` 和 `grep` 都得到成功结果 | 应用：默认只读回合由回环模型同批调用两者，核对路径和匹配行 | `tests/integration/test_tools.py` | `test_ac_tl_032` |
| AC-TL-033 | F-TL-020 | `read_skill` 读到 `.dsh/skills` 的正文，同名时不读 `.agents/skills`，也不读 `.claude/skills`。指向区外的技能目录、其他隐藏路径被拒绝 | 工作区 worker：写入两处技能、旧目录、区外目录符号链接和隐藏文件后调用 `read_skill` | `tests/integration/test_tools.py` | `test_ac_tl_033` |
| AC-TL-034 | F-TL-021 | 工作区没有同名时读到用户主目录技能，工作区同名仍优先。主目录根是符号链接，或技能目录指向家目录外时读不到 | 替换主目录根后调用 `read_skill` | `tests/unit/test_user_agents.py` | `test_ac_tl_034` |
| AC-TL-035 | F-TL-022 | 规则按文件名进入开发者说明且在团队说明之前。主目录内的文件符号链接进入，非 md 不进入，会话消息不含这段说明 | 替换主目录根后跑一轮，检查模型请求和会话消息 | `tests/unit/test_user_agents.py` | `test_ac_tl_035` |
| AC-TL-036 | F-TL-023 | 三处规则一起进入开发者说明。同名时 `.dsh/rules` 先于 `.agents/rules`，工作区先于主目录。工作区内的文件符号链接进入，非 md 不进入 | 三处写入同名与不同名规则后跑一轮 | `tests/unit/test_user_agents.py` | `test_ac_tl_036` |
| AC-TL-037 | F-TL-020、F-TL-021、F-TL-023 | 最后一级文件符号链接按落点加载：工作区目标可指向工作区内任意普通文件，主目录目标留在家目录且不指向当前工作区。区外目标和规则目录链接不进入 | 单测：工作区与主目录分别放置区内、区外和目录链接后读技能、跑一轮规则 | `tests/unit/test_user_agents.py` | `test_ac_tl_037` |
| AC-TL-038 | F-TL-020、F-TL-021 | 技能目录名是符号链接时，解析后的 `SKILL.md` 符合落点就读到正文。工作区落点须在工作区内，主目录落点须在家目录内且不在当前工作区 | 单测：三处技能根各放一份区内目录链接，并放一份区外目录链接 | `tests/unit/test_user_agents.py` | `test_ac_tl_038` |
| AC-TL-039 | F-TL-024 | 每次模型请求有独立的技能 `<system-reminder>`，其中 `<available_skills>` 只有名字和描述，框内说明是简体中文。第二次请求仍在。正文只出现在 `read_skill` 结果。目录不出现在用户消息 | 单测：写入带描述的技能后跑一轮，先核对目录，再调用 `read_skill` 核对第二次请求 | `tests/unit/test_user_agents.py` | `test_ac_tl_039` |
| AC-TL-040 | F-TL-024 | 同名技能目录只保留先找到的描述。没有单行 `description`、或值是 YAML 块标记的技能不出现 | 单测：`.dsh/skills` 与 `.agents/skills` 同名，另放无描述技能和块标量描述 | `tests/unit/test_user_agents.py` | `test_ac_tl_040` |
| AC-TL-041 | F-TL-024 | `disable-model-invocation: true` 的技能不进入目录，`read_skill` 返回 `skill_not_model_invocable`。低优先级同名不顶上 | 单测：高优先级标不可调用，低优先级同名有描述 | `tests/unit/test_user_agents.py` | `test_ac_tl_041` |
| AC-TL-042 | F-TL-024 | 描述超过 500 个字符时，目录保留前 497 个字符并接 `...`，连续空白收成一个空格 | 单测：写入超长且含连续空白的描述后跑一轮 | `tests/unit/test_user_agents.py` | `test_ac_tl_042` |
| AC-TL-043 | F-TL-022、F-TL-023 | 规则文件开头成对的 YAML 头不进入开发者说明，其后正文仍在。没有结束行的文件整篇进入。去掉头后没有正文的文件不进入 | 单测：主目录和工作区各放一份带 YAML 头的规则，另放一份未闭合的头和一份只有头的文件，跑一轮 | `tests/unit/test_user_agents.py` | `test_ac_tl_043` |
| AC-TL-044 | F-TL-025 | 第一次模型请求在技能目录之后出现工作区指令。顺序是用户全局、项目根、工作区。会话消息不含这段说明。没有指令文件时不出现该段 | 单测：写入家目录与项目指令后跑一轮，再在空工作区跑一轮 | `tests/unit/test_agent_instructions.py` | `test_ac_tl_044` |
| AC-TL-045 | F-TL-025 | 工作区是仓库子目录时读到项目根指令。同目录 `AGENTS.local.md` 出现在 `AGENTS.md` 之后。家目录根是符号链接、家目录文件指向当前工作区、项目文件指向项目根外时，这些文件不进入 | 单测：构造子目录工作区、本地 overlay 和三类越界链接后跑一轮 | `tests/unit/test_agent_instructions.py` | `test_ac_tl_045` |
| AC-TL-046 | F-TL-026 | 同组后一份与前一份去掉首尾空白后相同则不重复。用户全局或项目链超过 65536 字节时，更宽泛的整文件先省略，仍超出则截断最具体的一份 | 单测：写入重复正文和超预算文件后渲染指令 | `tests/unit/test_agent_instructions.py` | `test_ac_tl_046` |
| AC-TL-047 | F-TL-019 | `glob` 的 `docs/**` 列出嵌套普通文件；`path` 为 `.` 或 `./` 时与省略 `path` 一样从工作区根查找；`path` 为 `./docs` 时与 `docs` 列出同一组嵌套文件 | 单测：写入嵌套文件后分别用 `docs/**`、`path=.`、`path=./` 和 `path=./docs` 调用 `glob` | `tests/unit/test_workspace_files.py` | `test_ac_tl_047` |
| AC-TL-048 | F-TL-027 | 第一次模型请求在工作区指令之后出现工具用法。正文含阅读文本用 `read_file`、查找文件用 `glob`、搜索正文用 `grep`，并写明不要用 bash 的 cat、sed、head、tail、find、ls、grep 或 rg，需要上下文时再用 `read_file`。会话用户消息不含这段 | 单测：写入工作区 `AGENTS.md` 后跑一轮，检查指令段与工具用法段的先后、正文和会话消息 | `tests/unit/test_agent_instructions.py` | `test_ac_tl_048` |
| AC-TL-049 | F-TL-028 | `glob` 与 `grep` 的开始和结果事件里，具体 `path` 加不同的 `pattern` 时 `display` 为 `path 中 pattern`；`path` 省略、空串、`.` 或 `./` 时 `display` 等于 `pattern` | 应用：回环模型同批调用这些查找，核对公开 `tool_started` 与 `tool_result` 的 `display` | `tests/integration/test_tools.py` | `test_ac_tl_049` |

## 本次控制工具验收

AC-TL-026：2026-12-04，独立非编辑uv wheel的真实worker／发信前后屏障与独立读取重叠通过，Lua5.4注册校验与5项批次语义通过；安装版与内部合跑308项及172子测试通过、0skip。证据`.claude/subagent-delivery-acceptance/focused-unit-final.log`及`lua-second.log`，原TL-018／025旧包失败另列，不计本次通过。

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-24 | 本模块全部 | 未执行 | 规划阶段，尚无工具调度或测试实现 |
| 2026-11-25 | AC-TL-005–007 | 注册切片通过 | 安装版 wheel 验证声明、重名拒绝与副本；独立 Lua 5.4 验证服务域隔离及 Fiber 回收 |
| 2026-11-25 | AC-TL-001–003 | 执行切片通过 | 两个独立 Lua 进程在屏障处重叠，模型按调用顺序收到结果；取消回收两个进程，第三个调用未启动 |
| 2026-11-25 | AC-TL-004 | 未执行 | 当前只验证实例内唯一终态；待项目持久日志和迟到结果测试，不以实时帧替代 |
| 2026-11-25 | CLI 网页闭环 | 回环验收通过 | 安装版 CLI 从提示词驱动 `create_file` 写出 `todo.html`，同一调用 ID 的结果回传模型；离线 Chromium 验证添加待办、清空输入和拒绝空白输入 |
| 2026-11-25 | CLI 真实网关网页闭环 | 通过 | `localhost:11434` 的 Responses 接口以 `gpt-6.1-terra`、`high` 推理，安装版 CLI 调用 `create_file` 写出 `todo.html` 并成功结算；离线 Chromium 验证添加、清空与空白拒绝。带 `[1m]` 后缀的请求被网关以 `model_not_found` 拒绝，未调用工具 |
| 2026-11-26 | AC-TL-008–011 | 切片通过 | 安装版 worker 验证完整 Unicode 与空文件、唯一替换、摘要冲突、权限／链接拒绝及同文件并发；完整回归 56 项、12 个子测试通过 |
| 2026-11-26 | 真实模型编辑既有网页 | 通过 | 新会话执行 `read_file → edit_file → read_file → edit_file`，增加清理已完成；原网页未修改，差异与摘要保存，离线浏览器验证清理、计数、刷新及原有交互 |
| 2026-11-26 | AC-TL-012–013 | 切片通过 | 真实 worker 在两种协议向下一次模型请求提供图片；校验 call_id、原字节、路径拒绝、实例隔离及轮次超量。相关安装版回归 58 项通过 |
| 2026-11-26 | 多图与工具读图真实网关 | 通过 | `gpt-6.1-terra[1m]` 收到两张用户图片后调用 `read_image`，识别并排／上下布局并判断工具图片对应第一张；原始 JSONL 与摘要保留 |
| 2026-11-27 | AC-TL-014–025 | 旧安装红测复现 | `/tmp/dsh-lua-verify`：含 CLI 新验收共 31 项，29 失败、2 通过；旧写屏障与重复 ID 已满足。默认 10 未到屏障；缺公开参数；64 调用失败，65 错误码仍为 invalid_tool_batch；不计新安装通过 |
| 2026-11-27 | AC-TL-014–025 | 安装包切片通过 | 主代理从隔离候选源码构建安装，验证默认 10／单槽、补位、同批写屏障、PID 复用与调用级 Lua／require 隔离、应用模块快照、取消隔离、独立能力单槽及编辑替换、64／65 和非法配置。完整已实现回归 117 项、41 子测试通过，含双端实际发布入口文本对照；五组 Lua 5.4 回归通过。55 个已实现 AC 匹配，首版全量 116 项仍缺 61；AC-TL-004 不计通过 |
| 2026-11-27 | worker 故障内部单测 | 5 项通过 | `tests/unit/test_tool_pool.py` 验证异常不重放、失控 Lua 超时、重复取消启动、关闭占用及排队、已发布写入超时后先回收旧 PID 再推进新调用；日志 `/tmp/dsh-lua-task009.iUtrhw/tests.log` |
| 2026-12-02 | AC-TL-001–011、013 | TUI公开展示变更后回归通过 | 安装冻结wheel，工具／权限／持久Shell／子代理四文件92项通过，105.32秒；`/tmp/dsh-lua-tui-feedback-tools-fixed.log`。首次TL005装配失败在旧包同样复现，空注册表探针漏移除新tool-questions，只补隔离项，副本／排序／重名原断言不变；初始失败保留`/tmp/dsh-lua-tui-feedback-tools-regression.log`及旧包对照日志 |
| 2026-12-02 | AC-TL-012、014–025 | 公开展示变更后工具池回归通过 | 工具池与图片CLI节点30通过、15.14秒，`/tmp/dsh-lua-tui-feedback-tool-pool-final.log`；首次图片节点未设安装CLI入口而失败，显式DSH_LUA_EXECUTABLE绑定独立安装命令后复验，原断言不变 |
| 2026-12-09 | AC-TL-027、AC-TL-028 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/integration/test_tools.py::test_ac_tl_027 tests/integration/test_tools.py::test_ac_tl_028` 通过。子目录读取仍拒绝越界和链接。新建、编辑、读图写入已有子目录。缺父目录、绝对路径、`..`、隐藏段和符号链接失败。未重跑安装包 |
| 2026-12-09 | AC-TL-029 | 通过 | 可编辑环境 `tests/unit/test_application.py::ApplicationTests::test_ac_tl_029` 通过。`file_not_available` 原样返回。`RuntimeError` 为 `host_operation_failed` 加类名，结果不含异常文本。`test_ac_sa_020` 的工具结果带上同类名且不含密钥。未重跑安装包 |
| 2026-12-09 | AC-TL-030、AC-TL-031 | 通过 | 可编辑环境 `pytest tests/integration/test_tools.py::test_ac_tl_030 tests/integration/test_tools.py::test_ac_tl_031` 通过。`**/*.lua` 只列出普通文件。`grep` 返回行号和文本，符号链接另一侧不出现。未重跑安装包 |
| 2026-12-09 | AC-TL-032 | 通过 | 可编辑环境 `pytest tests/integration/test_tools.py::test_ac_tl_032` 通过。默认只读回合同批调用 `glob` 与 `grep`，路径和匹配行成功。4117 只读会话 `099f7944efee473bba98f81dab18cc92` 复验：`glob` 返回设计文件，`grep` 返回第 25 行。未重跑安装包 |
| 2026-12-09 | AC-TL-033 | 通过 | `pytest tests/integration/test_tools.py::test_ac_tl_033 -q` 通过。`.claude/skills` 优先于同名 `.agents/skills`，符号链接和其他隐藏路径失败，应用回合把正文交回模型。未重跑安装包 |
| 2026-12-10 | AC-TL-033 | 通过 | 可编辑环境 `pytest tests/integration/test_tools.py::test_ac_tl_033 -q` 通过。`.dsh/skills` 优先于同名 `.agents/skills`，`.claude/skills` 读不到。4117 运行 `bf7cced194a04983be3e069fd3b97fab` 在 `/tmp/rsi-skill-align` 读到 `.dsh/skills/demo/SKILL.md`，正文是对齐后的正文，退出码 0。未重跑安装包 |
| 2026-12-11 | AC-TL-034、AC-TL-035 | 源码单测通过 | `.venv/bin/python -m pytest tests/unit/test_user_agents.py -q --import-mode=importlib` 通过。工作区同名优先，主目录技能可读，符号链接读不到。规则按文件名进入开发者说明并位于团队说明之前。未在 4117 复验 |
| 2026-12-11 | AC-TL-036 | 源码单测通过 | 同上文件 `test_ac_tl_036` 通过。`.dsh/rules` 盖过 `.agents/rules` 与主目录同名，不同名三处都进入开发者说明。未在 4117 复验 |
| 2026-12-10 | AC-TL-008 | 通过 | 可编辑环境 `pytest tests/integration/test_tools.py::test_ac_tl_008 -q` 通过。工具列表有 `read_file`，没有 `preview_text`。4117 运行 `adb1f504c8984f13ad14e4e845d8b494` 交给模型 20 个工具，含 `read_file`，不含 `preview_text`，退出码 0。未重跑安装包 |
| 2026-12-15 | AC-TL-033–037 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_user_agents.py tests/integration/test_tools.py::test_ac_tl_033 -q --import-mode=importlib` 8 通过。最后一级文件符号链接按落点加载：工作区目标须在工作区内，主目录目标留在家目录且不指向当前工作区。目录符号链接和 `~/.agents` 根符号链接仍失败。未重跑安装包，未在 4117 复验 |
| 2026-12-15 | AC-TL-033、AC-TL-034、AC-TL-038 | 通过 | 可编辑环境同上文件加 `test_ac_tl_038`，6 通过。技能目录名符号链接在落点内可读：工作区两处和 `~/.agents/skills`。区外、指向当前工作区的主目录链接、`~/.claude/skills` 仍失败。未重跑安装包，未在 4117 复验 |
| 2026-12-15 | AC-TL-039–042 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_user_agents.py tests/integration/test_tools.py::test_ac_tl_033 -q --import-mode=importlib` 10 通过。开发者说明只有名字和描述，正文在 `read_skill` 结果里。同名留先找到的一份，无描述不列入。`disable-model-invocation: true` 不列入且读取被拒。超长描述截成 497 个字符加 `...`。未重跑安装包，未在 4117 复验 |
| 2026-12-15 | AC-TL-035、AC-TL-036、AC-TL-039–042 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_user_agents.py tests/unit/test_shell_process.py -q` 32 通过。规则、团队说明、技能目录各一段 `<system-reminder>`。第二次请求仍有目录，正文只在工具结果。`description: \|` 不进目录。未重跑安装包，未在 4117 复验 |
| 2026-12-15 | AC-TL-043 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_user_agents.py::test_ac_tl_043 tests/unit/test_user_agents.py::test_ac_tl_035 tests/unit/test_user_agents.py::test_ac_tl_036 tests/unit/test_user_agents.py::test_ac_tl_037 -q` 4 通过。成对 YAML 头不进开发者说明，正文仍在。未闭合的头整篇进入，只有头的文件不进入。未重跑安装包，未在 4117 复验 |
| 2026-12-15 | AC-TL-039 | 通过 | 可编辑环境 `.venv/bin/python -m pytest tests/unit/test_user_agents.py::test_ac_tl_039 -q` 1 通过。目录框内说明为简体中文，标签仍是 `<available_skills>` 与 `read_skill`。未在 4117 复验 |
| 2026-12-22 | AC-TL-044–046 | 通过 | `feat_check.sh . TL` 46/46。可编辑环境 `.venv/bin/python -m pytest tests/unit/test_agent_instructions.py tests/unit/test_user_agents.py -q --import-mode=importlib` 13 通过。用户全局、项目根、工作区按序进入独立 `<system-reminder>`，会话用户消息不含这段。子目录工作区读到根指令和 `.local.md`。家目录根符号链接、指向当前工作区的家目录文件、指向项目根外的项目文件不进入。同组重复正文只留先一份。超预算时先省略更宽文件再截断最具体一份。未重跑安装包，未在 4117 复验 |
| 2026-12-23 | AC-TL-030、AC-TL-047、AC-TL-048 | 通过 | `feat_check.sh . TL` 48/48。可编辑环境 `.venv/bin/python -m pytest tests/unit/test_workspace_files.py tests/unit/test_agent_instructions.py tests/unit/test_user_agents.py tests/integration/test_tools.py::test_ac_tl_030 tests/integration/test_tools.py::test_ac_tl_031 tests/integration/test_tools.py::test_ac_tl_032 -q --import-mode=importlib` 19 通过。`docs/**` 列出嵌套文件，`path=.` 从根查找。模型请求含工具用法。未重跑安装包 |
| 2026-12-23 | 工作台随机探索 | 通过 | 重启后的 4117，模型 `gpt-6.2-sol[1m]`，只读。提示未点名工具。会话 `b8857b265e554f978e22b23b70da1855` 用 grep/glob/read_file 共 14 次、bash 0 次。会话 `835a5ef4101a4240bc6c039bb01036f8` 用 grep/glob/read_file 共 8 次、bash 0 次。会话 `eef03398d93247509180282bf674342a` 用 grep/glob/read_file 共 17 次、bash 0 次。三次请求都带工具用法说明 |
| 2026-12-23 | AC-TL-030、AC-TL-047、AC-TL-048 | 通过 | `feat_check.sh . TL` 48/48。可编辑环境 `.venv/bin/python -m pytest tests/unit/test_workspace_files.py tests/unit/test_agent_instructions.py tests/integration/test_tools.py::test_ac_tl_030 tests/integration/test_tools.py::test_ac_tl_031 tests/integration/test_tools.py::test_ac_tl_032 -q --import-mode=importlib` 9 通过。`docs/**` 与 `path=.` 由集成测试列出嵌套文件。`path=./` 与 `path=./docs` 由单测覆盖。写入 `AGENTS.md` 后工具用法出现在工作区指令之后。未重跑安装包 |
| 2026-12-23 | AC-TL-049 | 通过 | `feat_check.sh . TL SB` 中 TL 49/49。可编辑环境 `test_ac_tl_049` 通过：具体 `path` 的开始和结果事件 `display` 等于该路径；省略、空串、`.`、`./` 时等于 `pattern`。重启后的 4117 运行 `486b43d8064641a8bd7b98516144f8fe`，会话 `ea3fca8a3fdc4228939398930f6e862d`，`glob` 的 `display` 为 `docs/designs`，退出码 0。本仓库聊天页 `http://127.0.0.1:4181/` 会话 `040504c5fa0746f4883b963fb200e599` 的 `grep` `display` 为 `lua/plugins/tool_batch.lua`。未重跑安装包 |
| 2026-12-23 | AC-TL-049 | 通过 | 具体路径再接 ` · pattern`。可编辑环境 `test_ac_tl_049` 通过：`pkg` 加 `pkg/*.txt` 的 `display` 为 `pkg · pkg/*.txt`，文件 `grep` 为 `pkg/note.txt · anchor-line`。聊天页改用 `qwen3.8-flash` 后会话 `cd6465b2762140b9a61e183e8bd397b8` 两次 `glob` 的 `display` 分别为 `docs/designs · *.md` 和 `docs/designs · **`。未重跑安装包 |
| 2026-12-23 | AC-TL-049 | 通过 | 分隔改为 `中`。`feat_check.sh . TL SB` 中 TL 49/49。可编辑环境 `test_ac_tl_049` 通过：`display` 为 `pkg 中 pkg/*.txt` 和 `pkg/note.txt 中 anchor-line`。聊天页 `4181` 模型 `qwen3.8-flash`，会话 `6329669001d6425f94cc86abb1673f8b` 两次 `glob` 的 `display` 为 `docs/designs 中 *.md` 和 `docs/designs 中 **`。未重跑安装包 |