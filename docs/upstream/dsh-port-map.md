# DSH 上游移植映射

## 基线与状态

调研基线为 DeepSeek Harness `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`，其中 vendored Cordis 为 `4.2.0-alpha.1`。基线只代表选定的比较目标，不代表任何行为已移植。表中本地标识是计划中的插件或模块，不是现有安装包。

| 上游组件 | 本地目标 | 范围及状态 |
|---|---|---|
| [Cordis](../../../deepseek-harness/vendor/cordis/package.json)、[Loader](../../../deepseek-harness/vendor/loader/package.json) | `lua/cordis`、`loader` | 首阶段，Context、Fiber、服务注入、事件及组合；未实测 |
| [dsh-agent](../../../deepseek-harness/packages/core/agent/package.json)、[dsh-agent-loop](../../../deepseek-harness/packages/core/agent-loop/package.json) | `agent`、`agent-loop` | 首版，轮次、步骤、取消和依赖卸载；未实测 |
| [dsh-llm](../../../deepseek-harness/packages/llm/llm/package.json)、[dsh-llm-deepseek](../../../deepseek-harness/packages/llm/llm-deepseek/package.json)、[dsh-system-prompt](../../../deepseek-harness/packages/core/system-prompt/package.json) | `llm`、`llm-deepseek`、`system-prompt` | 首版，模型流、工具定义装配与输入留痕；未实测 |
| [dsh-tools](../../../deepseek-harness/packages/core/tools/package.json)、[dsh-permission-presets](../../../deepseek-harness/packages/interaction/permission-presets/package.json) | `tools`、`permission-policy`、`tool-preview` | 首版，批次、调用结算、基础许可与审批；完整权限预设未承诺 |
| [dsh-session](../../../deepseek-harness/packages/core/session/package.json)、[dsh-session-persistence-sqlite](../../../deepseek-harness/packages/session/session-persistence-sqlite/package.json) | `session`、`session-storage-sqlite` | 首版按存储服务移植；项目布局、库与导出格式有意不同，不读写原版数据 |
| [dsh-subagent](../../../deepseek-harness/packages/subagent/subagent/package.json)、[dsh-subagent-spawn-in-process](../../../deepseek-harness/packages/subagent/subagent-spawn-in-process/package.json)、[dsh-tool-subagent](../../../deepseek-harness/packages/subagent/tool-subagent/package.json) | `subagent`、`subagent-local`、`tool-delegate` | 首版限定本地一级委派；远程、驻留、团队协作另记 |
| [dsh-base](../../../deepseek-harness/packages/bundle/base/cordis.patch.yml) | `bundles/base`、`profiles/backend` | 映射已纳入插件的装配关系；不宣称整套 profile 等价 |
| [dsh-hmr](../../../deepseek-harness/packages/boot/hmr/package.json)、[dsh-compaction-basic](../../../deepseek-harness/packages/compaction/compaction-basic/package.json)、[dsh-goal](../../../deepseek-harness/packages/goal/goal/package.json) | 按后续批次登记 | 自动热重载、压缩、目标不在首条切片；未移植 |

## 本地对账与轨迹输入

在本仓库根目录运行；`BASE`、`CANDIDATE` 必须是上游本地对象库中已存在的完整提交 ID，`UPSTREAM` 是其仓库根或裸仓路径。清单检查使用 Python 标准库及支持 `--no-lazy-fetch` 的 Git，不拉取缺失对象。只有显式为 `release` 指定两端发布入口才启动产品。

```sh
python3 tests/upstream/upstream_sync.py inventory "$UPSTREAM" "$BASE" "$CANDIDATE"
python3 tests/upstream/upstream_sync.py audit "$UPSTREAM" "$BASE" "$CANDIDATE" dispositions.json
python3 tests/upstream/upstream_sync.py release "$UPSTREAM" "$BASE" "$CANDIDATE" dispositions.json
python3 -B -m unittest discover -s tests/unit -p test_upstream_sync.py -v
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
python3 -B tests/upstream/upstream_sync.py release "$UPSTREAM" "$BASE" "$CANDIDATE" dispositions.json \
  --upstream-build "$UPSTREAM_BUILD" --node "$NODE" --local-cli "$LOCAL_CLI"
```

门禁启动构建后的 `dsh --profile sdk-minimal` 和安装版 `dsh-lua run`，给两端同一提示与回环模型回复，不使用真实凭据。当前 `single_text_turn` 只比较用户输入、助手正文和成功终态的相对顺序；模型协议、内置系统上下文、审批、工具及持久化都不属于该项等价声明。其他承诺行为缺专用采集器时仍阻断。

报告含 `audit`、`internal_matches`、本次采集的 `live` 和 `release`。离线轨迹匹配只计入 `internal_matches`；承诺的文本行为须与本次真实采集一致才可计入 `release.behaviors`。遗漏处置、未归类、承诺未验证或证据不符均不放行。退出码 `0` 为命令校验通过，`1` 为门禁阻断，`2` 为输入、构建入口或运行错误。工具不写水位、不发布；同步验收仍以[移植设计](../designs/D-PL-001-lua-cordis-parity.md#上游同步与发布)为准。
