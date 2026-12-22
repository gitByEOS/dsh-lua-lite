# DSH 上游移植映射

## 基线与状态

调研基线为 DeepSeek Harness `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`，其中 vendored Cordis 为 `4.2.0-alpha.1`。基线只代表选定的比较目标，不代表任何行为已移植。表中本地标识是计划中的插件或模块，不是现有安装包。

| 上游组件 | 本地目标 | 范围及状态 |
|---|---|---|
| [Cordis](../../../deepseek-harness/vendor/cordis/package.json)、[Loader](../../../deepseek-harness/vendor/loader/package.json) | `lua/cordis`、`loader` | 首阶段，Context、Fiber、服务注入、事件及组合；未实测 |
| [dsh-agent](../../../deepseek-harness/packages/core/agent/package.json)、[dsh-agent-loop](../../../deepseek-harness/packages/core/agent-loop/package.json) | `agent`、`agent-loop` | 首版，轮次、步骤、取消和依赖卸载；未实测 |
| [dsh-llm](../../../deepseek-harness/packages/llm/llm/package.json)、[dsh-llm-deepseek](../../../deepseek-harness/packages/llm/llm-deepseek/package.json)、[dsh-system-prompt](../../../deepseek-harness/packages/core/system-prompt/package.json) | `llm`、`llm-deepseek`、`system-prompt` | 首版，模型流、工具定义装配与输入留痕；未实测 |
| [dsh-tools](../../../deepseek-harness/packages/core/tools/package.json)、[dsh-permission-presets](../../../deepseek-harness/packages/interaction/permission-presets/package.json) | `tools`、`permission-policy`、`tool-preview` | 首版，批次、调用结算、基础许可与审批；完整权限预设未承诺 |
| [dsh-session](../../../deepseek-harness/packages/core/session/package.json)、[dsh-session-persistence](../../../deepseek-harness/packages/session/session-persistence/package.json)、[SQLite提供方](../../../deepseek-harness/packages/session/session-persistence-sqlite/package.json) | `session`、`session_persistence`、`session-persistence-sqlite` | 目标为事件真源与create/open/read/append/flush/close句柄；物理项目布局有意不同，不读写原版数据，持久行为未实现 |
| [dsh-session-checkpoint-policy](../../../deepseek-harness/packages/session/session-checkpoint-policy/package.json) | `session_checkpoint_policy` | 目标为模型／工具副作用前flush；本地公开持久事实也须先确认耐久，不能把上游内存append通知叫已落盘 |
| [dsh-session-projection](../../../deepseek-harness/packages/session/session-projection/package.json)、[dsh-session-query](../../../deepseek-harness/packages/session-query/session-query/package.json) | 会话纯投影、`session_query` | 运行和历史读取共用事实定义，不新增Python历史业务内核；暂不扩展全文搜索、持久cache或Web路由 |
| [dsh-attachment-local](../../../deepseek-harness/packages/attachment/attachment-local/package.json)、[dsh-session-log-export](../../../deepseek-harness/packages/session-query/session-log-export/package.json) | `attachment`、`session_export` | 目标为独立内容寻址对象和显式日志导出；本地格式、共同水位和原子发布保证有意不同，尚无动态持久化证据 |
| [dsh-subagent](../../../deepseek-harness/packages/subagent/subagent/package.json)、[dsh-subagent-spawn-in-process](../../../deepseek-harness/packages/subagent/subagent-spawn-in-process/package.json)、[dsh-tool-subagent](../../../deepseek-harness/packages/subagent/tool-subagent/package.json) | `subagent`服务、`subagent-spawn-in-process`提供方、`tool-subagent`消费者 | TASK-010实例内启动回执＋异步通知、Agent树／turn／activation及活跃8／深度1已通过优菈第5轮；实际双端发布入口本地spawn动态切片通过。首版只本地一级，远程、续聊、冷恢复另记 |
| [dsh-base](../../../deepseek-harness/packages/bundle/base/cordis.patch.yml) | `bundles/base`、`profiles/backend` | 映射已纳入插件的装配关系；不宣称整套 profile 等价 |
| [dsh-hmr](../../../deepseek-harness/packages/boot/hmr/package.json)、[dsh-compaction-basic](../../../deepseek-harness/packages/compaction/compaction-basic/package.json)、[dsh-goal](../../../deepseek-harness/packages/goal/goal/package.json) | 热重载、目标按后续批次；压缩见 [D-CP-001](../designs/D-CP-001-same-session-context-switch.md) | 热重载与目标未移植。压缩超限恢复切片已实现并经优菈Pass：同会话锁、明确超限、有界增量摘要、语义保留、成功原子批次及冷恢复；有意不做阈值预压／tokenMeter。回环53场景通过，不宣称与上游完整压缩行为动态等价 |

## TASK-010语义对账：实例内切片，非完整等价

| 行为 | 上游依据 | 本地规划与状态 |
|---|---|---|
| 统一工具 | [ToolDefinition.execute](../../../deepseek-harness/packages/core/tools/src/contracts.ts)、[NativeToolExecutor](../../../deepseek-harness/packages/core/tool-executor-native/src/index.ts) | 一个注册／策略／结算管线，Lua可信与worker仅是执行后端；不新增第二工具框架 |
| 启动与通知 | [tool-subagent](../../../deepseek-harness/packages/subagent/tool-subagent/src/index.ts)、[manager通知](../../../deepseek-harness/packages/subagent/subagent/src/manager.ts) | 原调用返回activation/name，最终答案另经父收件箱；旧等待式规划退役 |
| 树与执行期 | [SubagentActivation](../../../deepseek-harness/packages/subagent/subagent/src/types.ts)、[ActivationPool](../../../deepseek-harness/packages/subagent/subagent/src/activation.ts) | 树绑定精确根Agent；turn与activation分开，启动／收尾计活跃容量，默认8；首版深度固定1为范围收窄 |
| 结果等待 | [SDK wait](../../../deepseek-harness/packages/sdk/server/src/server.ts) | 父可正常结束一轮，通知可唤醒后续轮；请求树wait检查子及通知后再验稳定，不让父tool批次等子答案 |
| 权限及平台 | [child-agent策略](../../../deepseek-harness/packages/subagent/subagent/src/child-agent.ts)、[additionalWritableRoots](../../../deepseek-harness/packages/sandbox/sandbox/src/roots.ts) | 复用权限插件与子装配。可写档接受启动时点名的额外目录数组，工作区根仍只有一个。不加会话级 grant 表或 Shell 权限档。文件工具仍只走工作区相对路径 |
| 额外预算 | 本次核对subagent／agent-loop模块未见同口径全树请求次数准入 | 不将累计16、在途4、64KiB子答案、5秒收尾固化默认；未来策略另立验收 |

本地spawn异步路径已做动态发布入口对照：上游隔离构建sdk-minimal加正常patch装配subagent／spawn／tool，SDK首轮返回后显式session/wait；本地安装CLI。相同回环任务均4次模型请求，父先得启动回执、子屏障后放行，最终final-answer010且退出0。原始stdout与请求在`/var/folders/tk/v9rhdgr9509_1xpsntfggzq80000gn/T/dsh-lua-task010-mindrg1j`；不代表恢复、远程、完整权限或全部生命周期等价，不推进首版发布水位。TASK-009普通工具完成顺序事件与上游模型顺序提交差异保持已验收现状。

## 持久化语义对账：目标与有意差异

以下按固定基线源码核对，属于设计映射，不是动态行为通过记录；具体取舍见[D-PS-001](../designs/D-PS-001-project-storage.md)。

| 行为 | 上游实现依据 | 本地目标／差异 |
|---|---|---|
| append与耐久 | [Session](../../../deepseek-harness/packages/core/session/src/index.ts)、[句柄](../../../deepseek-harness/packages/session/session-persistence/src/handle.ts)、[checkpoint](../../../deepseek-harness/packages/session/session-checkpoint-policy/src/index.ts) | 对齐接纳／flush区分；本地公开持久帧只发已确认提交事实，可组提交，不强制逐事件fsync |
| 事件与状态 | [projection](../../../deepseek-harness/packages/session/session-projection/src/index.ts)、[SQLite schema](../../../deepseek-harness/packages/session/session-persistence-sqlite/src/sqlite.ts) | 事件是真源，其余纯fold／索引；不预设多张权威业务表，也不移植无需求的Segment／fork／迁移分支 |
| 项目与写权 | [路径](../../../deepseek-harness/packages/session/session-persistence-sqlite/src/paths.ts)、[lease](../../../deepseek-harness/packages/session/session-persistence-sqlite/src/lease.ts) | 上游共享库与逐会话写租约；本地项目目录名来自工作区路径，每项目库及项目单写者是既定范围差异；无workspace保留空绑定语义 |
| 子完成 | [子manager](../../../deepseek-harness/packages/subagent/subagent/src/manager.ts)、[持久inbox](../../../deepseek-harness/packages/core/agent-loop/src/inbox.ts) | 上游清理后尽力通知；本地以同库事件批次保证子activation结束与父待消息原子／唯一，不另建Outbox生命周期 |
| 恢复 | [resume](../../../deepseek-harness/packages/core/agent-loop/src/index.ts)、[repair](../../../deepseek-harness/packages/core/session/src/repair.ts) | 显式选择根、取得写权后修复所属未闭合事实；不全项目扫描或自动重跑，子一次性范围不扩展 |
| 历史请求 | [request/header](../../../deepseek-harness/packages/core/session/src/types.ts) | 上游按header和surface重建；本地复用已有model_input保存一份私有完整请求事实，公开帧脱敏；零Lua重建仅读记录原字段，不建另一请求表／ReplayEngine |
| 附件 | [本地对象](../../../deepseek-harness/packages/attachment/attachment-local/src/index.ts) | 对齐不可变对象与校验；保留本地原图JPEG／PNG及已有配额，不迁入图片变换和额外格式 |
| 导出 | [archive](../../../deepseek-harness/packages/session-query/session-log-export/src/archive.ts) | 上游逐会话流式ZIP、无manifest、可列缺失附件；本地同水位manifest目录、原子发布、缺损整体拒绝是明确增强，不兼容双策略 |

sdk-minimal的[发布组合](../../../deepseek-harness/packages/bundle/sdk-minimal/cordis.patch.yml)默认使用JSONL持久提供方与checkpoint-policy，并非SQLite。既有发布入口文本／spawn对照不能证明SQLite、跨会话事务、附件恢复或整树导出等价；新增行为需分别提供实际证据。

## TASK-016设计映射

| 上游依据 | 本地目标与差异 |
|---|---|
| `packages/jobs/jobs`、`jobs-local`、`tool-jobs` | Lua jobs与控制工具；只接受本进程真实owner，不接受无主桶；登记成功后才执行done；本地事务保证settled与inbox同批，不跨重启续跑 |
| `packages/shell/tool-bash-persistent`、`terminal/terminal-bash` | 每owner真实持久Bash、前台结果／后台id；不依赖长期server，不做pwsh／交互stdin；活Shell档位不可变 |
| `packages/sandbox/sandbox-local/src/profiles.ts` | macOS Seatbelt与Linux系统bwrap；三态沿文件效果词汇，不承诺根外禁读／禁网；不引入Landlock发行物与隐式回退，不搬上游临时目录写例外 |
| `packages/interaction/permission-presets`、`user-approval` | 两预设和ask／never；never拒绝待审不是自动允许；本地默认read-only＋ask，与上游默认选择不等价；不做auto／custom可选项 |

本节是源码对账，没有与上游发布入口的双端行为对照，不推进审计或发布水位。macOS 安装包已完成 JB/PM 产品验收；Linux bwrap 仍无实机。状态见[Jobs契约](../../tests/contracts/jobs_contract.md)和[权限契约](../../tests/contracts/permission_contract.md)，旧单轮文本／子代理对照不能代替。

## 本地对账与轨迹输入

先按[README](../../README.md#本地安装与运行)激活项目环境，在本仓库根目录运行；`BASE`、`CANDIDATE` 必须是上游本地对象库中已存在的完整提交 ID，`UPSTREAM` 是其仓库根或裸仓路径。清单检查使用 Python 标准库及支持 `--no-lazy-fetch` 的 Git，不拉取缺失对象。只有显式为 `release` 指定两端发布入口才启动产品。

```sh
python tests/upstream/upstream_sync.py inventory "$UPSTREAM" "$BASE" "$CANDIDATE"
python tests/upstream/upstream_sync.py audit "$UPSTREAM" "$BASE" "$CANDIDATE" dispositions.json
python tests/upstream/upstream_sync.py release "$UPSTREAM" "$BASE" "$CANDIDATE" dispositions.json
python -B -m unittest discover -s tests/unit -p test_upstream_sync.py -v
```

`inventory` 从两棵 Git 树及提交内的 `package.json` 读取包名，按当前 DSH 工作区布局识别包，不以本页映射表过滤新增包。对树项的类型、模式、对象 ID 或归属变化保留路径；根据包名在两端的存续情况生成 `added`、`modified`、`removed`。输出 `{version, base, candidate, changes}`，每项为 `{id, change, paths}`；`package:<包名>` 可含多条路径。Loader、引导、组合目录及可识别的配置文件另按 `composition:<路径>` 登记；不执行 YAML／`!!js`，不推断条目 ID 或依赖影响。无法归属的路径、未知布局的包清单和变动的子模块另列为 `unclassified:<路径>`，即使登记处置也会阻断发布。审计仍须人工核对组合条目、依赖者及同一文件里的不同行为。

`audit` 和 `release` 均重新计算待核清单，拒绝字段缺失、多余或重复的 JSON 对象。处置清单字段固定为 `{version, base, candidate, dispositions}`，版本为整数 `1`，提交须一致。每条处置包含以下字段：

| 字段 | 含义及限制 |
|---|---|
| `id`、`paths` | 生成的变更 ID，以及该 ID 下非空、不重复的路径数组；每个 ID 下的全部路径至少被一条处置列出 |
| `behavior`、`local` | 行为或配置变更键、本地映射，均非空；没有映射须明写，`id + behavior` 唯一 |
| `committed` | 布尔值；是否属于承诺范围，当前由审阅者根据映射及契约核实，不以清单自报放行发布 |
| `state` | `pending` 待移植、`verified` 提交行为对照供核验、`different` 有意不同、`out_of_scope` 不在当前范围 |
| `reason`、`impact` | 非空的处置理由及用户影响 |
| `evidence` | `verified` 必须给出 `{upstream, local}` 两份轨迹；其余状态必须为 `null` |

每份轨迹字段为 `{version, input_sha256, events}`。版本为整数 `1`，摘要是共同输入夹具的 64 位小写十六进制 SHA-256；门禁校验格式及两侧一致性，不把摘要当作入口来源。`events` 按公开顺序排列，首项必须是唯一 `input`，尾项必须是唯一 `terminal`；成功时必须有 `assistant`。事件字段固定如下，不支持的事件或字段会被拒绝，而不是丢弃后比对。

| `kind` | 其余字段及约束 |
|---|---|
| `input`、`assistant` | `text`，非空正文 |
| `permission` | `operation`，以及 `decision`：`allow`、`deny`、`requires_approval` |
| `failure` | `operation`、`code`、`message`，均为非空文本 |
| `terminal` | `state` 为 `succeeded`、`failed`、`cancelled`；`code` 对成功为 `null`，其余为非空错误码 |

## 实际发布入口对照

用候选提交导出隔离源码，使用上游锁文件和受支持的 Node 安装依赖，并在副本内构建 Host 产物。`UPSTREAM_BUILD` 指向该副本；`LOCAL_CLI` 指向由本地 wheel 安装的 `dsh-lua`。维护者须保证两端构建来源可信并与对照提交或源码一致；仅传路径并不能验证产物来源。不修改上游工作树。

```sh
# 在上游隔离副本内构建
pnpm install --frozen-lockfile
pnpm run build:native-system
pnpm exec tsx scripts/compile-referenced-projects.ts host-libraries

# 回到本仓库根目录执行门禁
python -B tests/upstream/upstream_sync.py release "$UPSTREAM" "$BASE" "$CANDIDATE" dispositions.json \
  --upstream-build "$UPSTREAM_BUILD" --node "$NODE" --local-cli "$LOCAL_CLI"
```

门禁启动构建后的 `dsh --profile sdk-minimal` 和安装版 `dsh-lua run`，给两端同一提示与回环模型回复，不使用真实凭据。当前 `single_text_turn` 只比较用户输入、助手正文和成功终态的相对顺序；模型协议、内置系统上下文、审批、工具及持久化都不属于该项等价声明。其他承诺行为缺专用采集器时仍阻断。

报告含 `audit`、`internal_matches`、本次采集的 `live` 和 `release`。离线轨迹匹配只计入 `internal_matches`；承诺的文本行为须与本次真实采集一致才可计入 `release.behaviors`。遗漏处置、未归类、承诺未验证或证据不符均不放行。退出码 `0` 为命令校验通过，`1` 为门禁阻断，`2` 为输入、构建入口或运行错误。工具不写水位、不发布；同步验收仍以[移植设计](../designs/D-PL-001-lua-cordis-parity.md#上游同步与发布)为准。
