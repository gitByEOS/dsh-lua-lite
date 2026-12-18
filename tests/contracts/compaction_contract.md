# 验收契约：上下文切换

> 功能来源：[上下文切换](../../docs/features/compaction.md)；设计：[D-CP-001](../../docs/designs/D-CP-001-same-session-context-switch.md)
> 先运行 `feat-verify check`，失联即停止，不进入测试执行。门禁通过后按[独立安装包流程](../../README.md#独立安装包验收)准备并激活验收环境后，使用`python -m pytest --import-mode=importlib`运行表中节点。缺失、skip 或阻塞均非通过。

## 验收清单

| AC 编号 | 关联功能编号 | 验收项目 | 验收手段 | 验收脚本 | 测试名 |
|---|---|---|---|---|---|
| AC-CP-001 | F-CP-001 | 网关确认上下文超限后，下一份 `model_input` 含摘要且不含被遮蔽原文；替换后请求没有变短时不重试 | 集成：安装版回环网关先返回上下文超限，再检查下一份已提交 `model_input` 与重试次数 | `tests/integration/test_compaction.py` | `test_ac_cp_001` |
| AC-CP-002 | F-CP-002 | HTTP 与 SSE 确认代码归一为同一超限；其他失败不压缩 | 安装版回环：参数化 HTTP 400／413／422 及 SSE failed／incomplete／error 的白名单代码；对无确认代码的 413、invalid_request_error、401、429、500、网络失败及普通 incomplete 断言零 start、零辅助请求；错误体敏感串不出现在公开记录 | `tests/integration/test_compaction.py` | `test_ac_cp_002` |
| AC-CP-003 | F-CP-003 | 当前输入、通知及最近完整工具交换保持原样，非连续遮蔽不误删 | 安装版嵌入：旧历史夹入当前用户多图输入、已接纳 inbox、两组工具交换及系统头部；捕获下一份普通请求，精确比较保留消息、角色、call_id、完整配对和来源顺序；最近真实用户输入在纯通知续轮仍保留 | `tests/integration/test_compaction.py` | `test_ac_cp_003` |
| AC-CP-004 | F-CP-004 | 已超窗全文不被原样再次发送，分块缩小后消费全部材料 | 安装版回环：按实际材料字节上限拒绝过大辅助请求，接受减半块；以顺序标记核对每段材料完整覆盖、滚动摘要传递、输出上限参数；辅助 purpose、来源和计时不混入普通回答或文本 preview | `tests/integration/test_compaction.py` | `test_ac_cp_004` |
| AC-CP-005 | F-CP-004、F-CP-001 | 部分摘要、空摘要、过长或截断输出均不替换，辅助尝试有界 | 安装版回环：参数化空白、tool_calls、incomplete、超过 8 KiB、完整但未缩短，以及单字符／单图仍超窗；用多段材料命中第 64 次请求上限，断言无第 65 次、零 replace、失败 end、保留原超限；每个已打开流关闭且释放供给，辅助 tool_calls 在本轮及冷恢复均不生成工具交换或副作用 | `tests/integration/test_compaction.py` | `test_ac_cp_005` |
| AC-CP-006 | F-CP-005 | 两轮成功压缩后冷重放与在线表面相同，旧原文仍可查询及导出 | 安装包双进程：完成 S1 与 S2 后关闭重开同一 session，比较实际普通模型请求与在线消息；特别覆盖旧摘要 seq 大于保留旧输入 seq 的顺序；分页 `read_events` 与导出核对所有原文及旧摘要仍在 | `tests/integration/test_compaction.py` | `test_ac_cp_006` |
| AC-CP-007 | F-CP-005 | 成功三事件原子可见，孤立开始显式恢复闭合且重复恢复无新增 | 安装包进程屏障：在 start 后、成功批次提交前／后终止写进程；独立只读查询必须看到旧表面或完整成功批次，不能见孤立 replace；只读不修复，显式恢复仅补一次 interrupted end、不发模型工具请求，其他根不变；损坏的孤立 replace 明确拒绝 | `tests/integration/test_compaction.py` | `test_ac_cp_007` |
| AC-CP-008 | F-CP-006 | 取消优先于超限，模型许可不绕过，已提交替换不回滚 | 安装版嵌入：分别在辅助供给等待、摘要流中、成功批次开始前及提交后重试前设屏障取消；断言 cancelled 终态、取消后零新请求、资源归还；按提交结果检查有无 replace；权限提供方拒绝辅助调用时无模型副作用 | `tests/integration/test_compaction.py` | `test_ac_cp_008` |
| AC-CP-009 | F-CP-006、F-CP-005 | 持久化失败或提交未知后不继续请求，不把未知写入解释为未提交 | 安装版存储故障注入：覆盖 start flush、成功原子批次和重试前屏障失败；普通重试零调用、写句柄不再推进、不自动重发成功批次；重新取得写权后按实际已提交批次恢复，无伪造失败 end | `tests/integration/test_compaction.py` | `test_ac_cp_009` |
| AC-CP-010 | F-CP-007 | 同一步至多一次恢复，工具副作用和 step 预算不重置 | 安装版回环：一次工具产生可计数写入，再连续两次普通超限；断言仅一轮压缩、仅一次普通重试、step／turn／session 不变、已完成工具计数为一；后续新步骤获得独立恢复机会，摘要辅助次数不计入 max_steps | `tests/integration/test_compaction.py` | `test_ac_cp_010` |
| AC-CP-011 | F-CP-008 | 图片真实送模且公开脱敏，压缩不删除对象或旧引用 | 安装版回环：旧图进入辅助视觉请求、保留图进入普通重试，核对 data URL 解码后字节、顺序及重复；公开事件和 CLI JSONL 无 base64／令牌；压缩后读取与导出仍取得原图，缺损对象明确失败 | `tests/integration/test_compaction.py` | `test_ac_cp_011` |
| AC-CP-012 | F-CP-009、F-CP-001 | 无 max_context、无可摘要材料及保留消息仍超窗时明确停止 | 安装版嵌入：参数化省略窗口、只有当前输入、只有完整保留交换，以及可压缩后保留部分仍超窗；分别核对零辅助请求或单次有界恢复、原始输入未截断、无额外会话和原超限终态 | `tests/integration/test_compaction.py` | `test_ac_cp_012` |
| AC-CP-013 | F-CP-009、F-CP-005 | 父锁不阻断子完成入箱，父子表面及锁互不干扰 | 安装版父子屏障：父摘要挂起时完成子，核对 child activation 与父 pending inbox 仍原子持久化；父当前快照不变，下一步骤接纳一次通知；子压缩只改子表面，无一次性子续聊和其他根扫描 | `tests/integration/test_compaction.py` | `test_ac_cp_013` |
| AC-CP-014 | F-CP-010 | 一次超限只产生一次摘要请求，模型输出一个 `<summary>`，同一会话继续当前步骤 | 安装版回环：普通请求返回确认超限后，断言恰好一次 `purpose=compaction`；其输出为一个 `<summary>` 标签。提交后的下一份普通 `model_input` 含标签内正文、不含被遮蔽原文，且 `session_id` 与失败请求相同 | `tests/integration/test_compaction.py` | `test_ac_cp_014` |
| AC-CP-015 | F-CP-011 | 第二次压缩后最新检查点仍含第一轮用户原句 | 安装版回环：同一 `session_id` 上先后两次确认超限。第二次摘要请求的已有检查点含第一轮原句；替换后的普通输入仍含该原句，且没有新的 `session_id` | `tests/integration/test_compaction.py` | `test_ac_cp_015` |
| AC-CP-016 | F-CP-012 | 手动声明 128k 时，超限后只接受一次装得下的摘要请求 | 安装版：`模型名[128k]` 或 `ApplicationSpec.max_context=128000`。回环网关在普通请求字节数大于 128000 时返回确认超限，在摘要请求字节数不大于 128000 时接受。断言摘要请求一次且被接受，随后普通重试被接受。另将单块可摘要材料设为大于 128000，断言零 replace、失败 end、原超限保留 | `tests/integration/test_compaction.py` | `test_ac_cp_016` |

AC-CP-001 的原编号与验收原义保留；其中“下一份”指压缩提交后的下一份普通模型输入，辅助请求用 `purpose = compaction` 明确区分。多场景可参数化，但不能仅以 happy path 匹配节点后声明整项通过。

### 必跑补充节点

以下节点补齐同一 AC 的边界，不能只运行主表函数后宣布整项通过。

| 关联 AC | 验收脚本 | 必跑测试名 | 额外断言 |
|---|---|---|---|
| AC-CP-003 | `tests/integration/test_compaction_boundaries.py` | `test_ac_cp_003_current_images_claimed_notice_and_system_headers`、`test_ac_cp_003_notification_only_turn_keeps_latest_real_input` | 已接纳通知、系统头部、当前多图组合；纯通知续轮保留最近真实输入 |
| AC-CP-005 | `tests/integration/test_compaction_boundaries.py` | `test_ac_cp_005_single_indivisible_image_overflow_stops` | 单图拒绝即停止，不拆分、跳过或提交部分摘要 |
| AC-CP-008 | `tests/integration/test_compaction_cancellation.py` | `test_compaction_cancel_boundaries`（supply／before_commit／after_commit）、`test_compaction_auxiliary_approval_denied` | 真实供给等待、批次提交前后取消及辅助审批拒绝；供给可复用、零普通重试 |
| AC-CP-010 | `tests/integration/test_compaction_boundaries.py` | `test_ac_cp_010_later_step_gets_its_own_recovery` | 同一 turn 的两个步骤各恢复一次，max_steps 不额外消耗，工具只写一次 |
| AC-CP-011 | `tests/integration/test_compaction_boundaries.py` | `test_ac_cp_011_cli_session_jsonl_redaction_and_missing_compacted_asset` | 真实 CLI 压缩 JSONL 脱敏、provider 私有材料不外泄、压缩后缺图明确失败 |
| AC-CP-013 | `tests/integration/test_compaction_boundaries.py` | `test_ac_cp_013_child_compaction_does_not_lock_or_replace_parent` | 子自身压缩不改变父表面与锁，不带入父历史 |


## 验证层次与故障注入

| 层次 | 验证内容 | 边界 |
|---|---|---|
| Lua 5.4 单测 | 消息来源分区、整批工具不可拆、非连续遮蔽、系统头部顺序、重复／越界／跨会话来源拒绝、替换与重放同构 | 不代替安装版真实请求及持久化验收，不以未实现空测试消除失联 |
| 安装版集成 | 上表全部公开行为；回环网关按实际输入决定超限，不无条件接受摘要请求 | 假模型不证明摘要语义无损，只证明输入完整、容量闭环及状态契约 |
| 故障注入 | 通过测试替换现有存储提供方或在测试进程设置事务屏障 | 不新增仅供测试的产品入口，不用固定休眠代替提交屏障 |
| 真实 CLI | 原有 run／JSONL 验证事件归属、purpose、敏感信息边界及取消退出；可纳入 AC-CP-011 参数化 | 不使用进程内迭代替代实际发布入口，不把文档核对算产品验收 |

## 执行记录

| 日期 | AC 编号 | 结果 | 证据 |
|---|---|---|---|
| 2026-11-30 | AC-CP-001 | 未执行 | 验收已登记，实现和测试都未写 |
| 2026-11-30 | AC-CP-002–013 | 未执行 | 按审查补齐超限分类、保留、摘要容量、原子恢复、取消、工具、图片和父子边界；测试锚点仍待实现，不运行产品验收 |
| 2026-11-30 | AC-CP-001–013 | 锚点检查不通过，非产品验收 | 实际扫描全库 171 AC，119 个有锚点、52 个失联、0 幽灵；CP 为 0/13。脚本子进程缺少 rg 曾误报跳过，导出现有 rg 函数后重跑取得上述结果；不将跳过当通过 |
| 2026-11-30 | AC-CP-001–013 | 实现回归通过，QA 未放行 | 安装 wheel 后 CP 43 个参数例通过，HTTP 17 项及 131 子测试通过；CP 锚点 13/13，全库仍39失联。优菈首轮发现 Unicode 空白摘要及中间分块来源丢失，修复后两项独立复验通过；仍有子代理临界超时与安装版边界覆盖缺口，未标功能或任务完成 |
| 2026-11-30 | AC-CP-001–013及全部补充节点 | 优菈独立 Pass，仅超限恢复切片 | CP53场景（43＋6＋4）通过；独立完整安装wheel回归322项、172子测试，450.90秒，0失败0跳过；Lua5.4安装包7文件通过（压缩13组）。候选与安装包50文件逐字相同，wheel SHA256 `22dc7f7d42a8f44ec5efd290678b7a1eac8adefeaeaae9ee110253dd633191bf`；不放行阈值预压或首版 |
| 2026-11-30 | AC-CP-008、回归SA014 | 失败已复现并闭环，不删除历史失败 | CP008旧全量1失败315通过，真实RST未设置断连屏障；补获ConnectionResetError且保留断连断言，QA十次观测6 EOF／4 RST均取消、零替换重试且供给复用。SA014重复物理flush去重后原20秒不变，QA三次18.08／16.06／16.57秒及独立全量11.80秒通过；主代理322项及172子测试亦全过 |
| 2026-11-30 | 全库锚点 | 非首版通过 | 171 AC中132匹配，39历史失联、0幽灵；CP13/13。真实上游入口已配置并实测，不将缺配置skip算通过；语义无损、真实断电及任意负载下时延仍未验证 |
| 2026-12-18 | AC-CP-014–016 | 未执行 | 工作区已改一次摘要。这三项安装版测试未写，不标通过，也不改 AC-CP-004 已通过的分块记录 |
