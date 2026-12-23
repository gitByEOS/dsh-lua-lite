# 并行工具

## 概述

| 字段 | 说明 |
|---|---|
| 业务目标 | 独立工具调用不必等同批其他工具结束才开始 |
| 边界 | 只读／无副作用Lua工具并行；TASK-010已在统一工具管线同批启动subagent并返回回执，子最终答案另发通知，不扩展有副作用并行面 |
| 关键概念 | 调用批次、独立调用、结算、排队取消 |

## 功能清单

| 状态 | F 编号 | 可观测结果（主体在触发条件下产生） | design |
|---|---|---|---|
| ✓ | F-TL-001 | 模型同批发出两个可并行的同插件调用时，后发调用可以在前一个完成前推进 | D-TL-001 |
| ✓ | F-TL-002 | 同批工具乱序完成时，模型收到的结果仍按原调用顺序排列 | D-TL-001 |
| ✓ | F-TL-003 | 用户取消尚在排队的工具所属轮次时，该工具不开始执行 | D-TL-001 |
| × | F-TL-004 | 用户取消已启动的工具所属轮次时，每个未结算调用只有一个最终结果 | D-TL-001 |
| ✓ | F-TL-005 | 插件可查找本服务域内已激活的工具；同名注册不覆盖、声明不被调用方改写 | D-TL-001 |
| ✓ | F-TL-006 | 插件撤销注册、激活失败或退场后，其他插件不再发现对应工具 | D-TL-001 |
| ✓ | F-TL-007 | 模型可用 `read_file` 读取工作区普通文本的完整正文与内容摘要。工具列表不含 `preview_text` | D-TL-001 |
| ✓ | F-TL-008 | 在工作区写权限下，模型可按读取摘要和唯一原文替换编辑已有文件；原文歧义、内容已变化或权限不足时原文件保持不变 | D-TL-001 |
| ✓ | F-TL-009 | 模型可调用 `read_image` 读取获准工作区图片并在下一次请求实际看到图像，公开结果只显示与调用关联的摘要 | D-CL-003 |
| ✓ | F-TL-010 | 用户默认可同时推进 10 项只读调用，释放一槽即推进第 11 项；可配置为 1 槽，同批写操作阻隔前后读取 | D-TL-001 |
| ✓ | F-TL-011 | 工具进程可跨调用复用，但每次调用的 Lua 局部状态和模块缓存独立；应用关闭后进程与目录资源全部回收 | D-TL-001 |
| ✓ | F-TL-012 | 可信调用方可为每应用传入工具源码快照；同进程的其他应用和后续映射修改不改变本应用执行结果，纯计算工具不能取得文件能力 | D-TL-001 |
| ✓ | F-TL-013 | 用户取消一轮时，其他轮次正在执行的工具继续完成；能力执行容量为 1 时读取和编辑仍可结算 | D-TL-001 |
| ✓ | F-TL-014 | 用户单批可执行至多 64 项工具调用，65 项或重复 ID 在任何工具派发前整批拒绝；非法容量或模块在创建应用时拒绝 | D-TL-001 |
| ✓ | F-TL-015 | 有副作用控制工具可声明排他屏障，前项结算后才执行，完成后才推进后项；普通独立工具仍并发，声明不能扩大写入／执行能力 | D-TL-001 |
| ✓ | F-TL-016 | 模型可用相对路径读取工作区子目录中的普通文本并得到完整正文与摘要；越界、隐藏段、符号链接和硬链接被拒绝 | D-TL-001 |
| ✓ | F-TL-017 | 模型可用与读取相同的工作区相对路径新建文本、编辑已有文本和读取图片。父目录必须已存在。绝对路径、`..`、隐藏段和符号链接被拒绝 | D-TL-001 |
| ✓ | F-TL-018 | 工具调用宿主失败时，结果中的 `code` 是 `ApplicationError.code`。未知异常的 `code` 仍是 `host_operation_failed`，并带异常类名，不带异常文本 | D-TL-002 |
| ✓ | F-TL-019 | 模型可用 `glob` 按相对模式列出工作区内普通文件，并用 `grep` 按正则得到路径、行号和该行文本。不含 `/` 的 glob 模式匹配任意深度的文件名，`**` 跨越目录。`path` 省略、空串、`.` 或 `./` 时从工作区根查找。以 `./` 开头的相对路径去掉该前缀后查找。各最多 100 条。隐藏段、符号链接、绝对路径和 `..` 不进入结果 | D-TL-003 |
| ✓ | F-TL-020 | 模型可用 `read_skill` 读取工作区 `.dsh/skills/<name>/SKILL.md`。同名时它优先于 `.agents/skills`。`<name>` 和 `SKILL.md` 可以是符号链接，解析后的文件必须在工作区内。`.claude/skills`、`.dsh` 或 `skills` 这两级的目录链接、工作区外目标和隐藏文件被拒绝。成功结果带技能名和正文 | D-TL-004 |
| ✓ | F-TL-021 | 工作区没有同名技能时，`read_skill` 读到 `~/.agents/skills/<name>/SKILL.md`。工作区同名仍优先。`<name>` 和 `SKILL.md` 可以是符号链接，解析后的文件必须在家目录内且不在当前工作区。`~/.agents` 或 `skills` 这一级是符号链接时读不到 | D-TL-005 |
| ✓ | F-TL-022 | `~/.agents/rules` 下按文件名排序的 `.md` 出现在每次模型请求的一段 `<system-reminder>` 里，并位于团队说明之前。文件开头成对的 YAML 头不出现，只保留其后的正文。文件可以是符号链接，目标必须是家目录内、当前工作区外的普通文件。非 `.md` 和目录符号链接不出现。这段说明不写入会话消息 | D-TL-005 |
| ✓ | F-TL-023 | 工作区 `.dsh/rules`、`.agents/rules` 与 `~/.agents/rules` 的 `.md` 一起进入规则那段 `<system-reminder>`。同名只留先找到的一份，顺序与技能相同。文件开头成对的 YAML 头不出现，只保留其后的正文。工作区文件符号链接的目标必须落在工作区内。非 `.md` 和目录符号链接不进入 | D-TL-005 |
| ✓ | F-TL-024 | 每次模型请求另有一段 `<system-reminder>`，其中 `<available_skills>` 只列出已发现技能的名字和描述，不含正文。框内说明是简体中文。同名只留先找到的一份。没有单行 `description`、或值是 YAML 块标记的，不列入。`read_skill` 才返回正文。`disable-model-invocation` 为真的技能不列入，读取也被拒绝。描述超过 500 个字符时保留前 497 个并接 `...`。这段目录不写入会话消息 | D-TL-006 |
| ✓ | F-TL-025 | 每次模型请求在技能目录之后另有一段工作区指令 `<system-reminder>`。内容来自用户全局 `AGENTS.md`，以及项目根到工作区各目录的 `AGENTS.md`、`CLAUDE.md` 与对应 `.local.md`。没有可读文件时不出现这段。这段说明不写入会话消息 | D-TL-007 |
| ✓ | F-TL-026 | 同一候选组里内容相同的后一份指令不重复出现。用户全局与项目指令各受 65536 字节限制：先省略更宽泛的整文件，再截断剩下最具体的一份 | D-TL-007 |
| ✓ | F-TL-027 | 每次模型请求在工作区指令之后另有一段工具用法 `<system-reminder>`。可见 `read_file` 时写明阅读文本用 `read_file`，不要用 bash 的 cat、sed、head 或 tail。可见 `glob` 时写明查找文件用 `glob`，不要用 bash 的 find 或 ls。可见 `grep` 时写明搜索正文用 `grep`，不要用 bash 的 grep 或 rg，需要上下文时再用 `read_file`。这段说明不写入会话消息 | D-TL-003 |
| ✓ | F-TL-028 | `glob` 与 `grep` 的开始和结果事件里，具体 `path` 且 `pattern` 非空又不同于该路径时，`display` 为 `path 中 pattern`；没有可用 `pattern` 时等于该 `path`。`path` 省略、空串、`.` 或 `./` 时 `display` 等于 `pattern` | D-TL-003 |

F-TL-010–014 已通过安装包切片验收，证据见工具契约；持久唯一终态 F-TL-004 仍未执行，归 TASK-011。

## DSH 对照

- [@deepseek-ai/dsh-tools](../../../deepseek-harness/packages/core/tools/package.json)：对照工具注册、调度与结算
- [@deepseek-ai/dsh-tool-executor-native](../../../deepseek-harness/packages/core/tool-executor-native/package.json)：参考执行器接线，不等同于本地隔离 Lua worker
- [@deepseek-ai/dsh-tool-fs](../../../deepseek-harness/packages/fs/tool-fs/package.json)：参考文本读取与唯一匹配编辑；本地工具名、摘要前置条件与根目录边界独立定义，不宣称完整等价

### 精简组合：默认工具集（部分实现）

对照上游 [`@deepseek-ai/dsh-sdk-minimal`](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/bundle/sdk-minimal/cordis.patch.yml)，参考提交为 `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`。默认只暴露当前平台的一种持久 Shell 和 `read_image`，不单独暴露文本读取、写入、编辑或补丁工具。

| 模型工具 | 上游装配条目 | 上游实现包 | 本地目标 |
|---|---|---|---|
| `bash` | `persistent-bash` | [`@deepseek-ai/dsh-tool-bash-persistent`](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/shell/tool-bash-persistent/package.json) | macOS／Linux 下保留 Shell 状态；经宿主授权在工作区创建待办网页等文件，不把写操作纳入并行批次 |
| `pwsh` | `persistent-pwsh` | [`@deepseek-ai/dsh-tool-pwsh-persistent`](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/shell/tool-pwsh-persistent/package.json) | Windows 下替代 `bash`，两者不同时暴露；当前 CLI 未支持 Windows |
| `read_image` | `tool-fs` | [`@deepseek-ai/dsh-tool-fs`](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/fs/tool-fs/package.json) | 本地已提供 JPEG／PNG 内存图片工具，不承诺持久附件；上游依赖附件服务，默认由 [`@deepseek-ai/dsh-attachment-local`](https://github.com/deepseek-ai/deepseek-harness/blob/4b399c39a6d1479cd84ca591b4d7c88e24d38a96/packages/attachment/attachment-local/package.json) 提供；不是写网页的前置条件 |

对齐工具集合，不照搬上游 `danger-full-access` 默认权限。同步时同时核对组合条目的启用条件、实现包的工具注册与可见行为、依赖及权限变化，并将差异记入[上游移植映射](../upstream/dsh-port-map.md)。参考提交不代表已通过双端行为验收。

## 阻塞延后

| 功能或依赖 | 阻塞原因 | 解除条件 |
|---|---|---|
| 有副作用的工具并行 | 目前没有冲突或幂等契约 | 按能力设计资源与冲突规则后单独验收 |

## 明确不做

| 排除事项 | 排除原因 |
|---|---|
| 自动推断工具调用依赖 | 模型给出的顺序不是可靠依赖关系 |
| 无通用 Shell 时提供 `danger-full-access` | 本地没有绕过工作区 `dir_fd` 的可观测差异。三态见 [D-PM-001](../designs/D-PM-001-sandbox-presets.md) |
| 读写文件后发现嵌套 `AGENTS.md`，以及指令变更或移除通知 | 本切片只加载工作区当前基线链 |
