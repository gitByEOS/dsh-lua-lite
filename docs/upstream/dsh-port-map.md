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

## 同步记录模板

同步工具以两个固定提交的包清单、Loader 条目及映射路径生成待核清单；上游新增包不能因未列在本表而被忽略。按 `上游包／条目 ID + 行为键` 逐项登记变更类型、公开行为或配置变化、本地映射、处置及对照证据；一个插件已有覆盖不代表它的新功能已覆盖。机器清单约定、生成器和发布门禁随第一阶段实现，本表只记录调研基线。

处置只用「待移植」「行为验证通过」「有意不同」「不在当前范围」；后两项写明原因和用户影响。「待移植」可保留在审计记录，但不得推进其对应行为的通过水位；已承诺支持的行为变更未移植时阻断同步发布。上游移除也要逐项记录；变动涉及多个插件时同时检查依赖者和组合文件。

同步验收以[移植设计](../designs/D-PL-001-lua-cordis-parity.md)为准。发布记录分别写「已审计到的上游提交」和「已通过对照的行为集合」，不把提交推进当成全量功能同步。上游 npm、JS 插件源码及会话文件不是兼容目标。
