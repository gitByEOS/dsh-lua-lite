# D-PL-001 Lua Cordis 与上游同步迭代

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | Python 内核加 Lua 工具不能移植 DSH 的服务装配、替换与生命周期，也无法持续追踪上游插件演进 |
| 技术背景 | DSH 的 Agent、轮次、模型、工具与会话本身就是插件；[Cordis 基础语义](../../../deepseek-harness/docs/cordis-primer.md#L7-L45)及[释放顺序](../../../deepseek-harness/vendor/cordis/README.md#L103-L115)是移植依据 |
| 目标边界 | Lua 5.4 取代 JS／TS 的插件层；按行为移植，不兼容 JS 源码、npm 插件二进制接口或 Node 启动器 |

## 关联功能

[插件移植](../features/plugins.md)

## 架构设计

### 用法与接口

在仓库根目录设置 `LUA_PATH='lua/?.lua;;'`，用 `lua5.4` 运行以下示例：

```lua
local Context = require("cordis.context")
local root = Context.new()
root:provide("logger", "应用日志")
root:provide("tools", "根域工具")

local workspace = root:extend():isolate("tools", "工作区")
local view, issue = workspace:resolve({ tools = true, logger = true })
assert(view == nil and issue.code == "missing_required_services" and issue.names[1] == "tools")
workspace:provide("tools", "工作区工具")

local peer = root:isolate("tools", "工作区")
view = assert(peer:resolve({ tools = true, telemetry = false }))
assert(view.tools == "工作区工具" and view.telemetry == nil)
assert(view.logger == nil and view:get("logger") == "应用日志")
```

`Context.new()` 创建独立根；`extend()` 继承作用域、注入视图和 Fiber 归属。`isolate(name, label)` 仅切换指定服务的域，不回落；同根、同服务名、同标签共享。标签用字符串或表，表按身份匹配；不传标签则每次创建新域。`provide()` 不接受 `nil`，同域重复提供会报错，并返回撤销句柄。`get()` 查询选中域，不受注入声明限制；若自身提供或持有该实现，启动或退场时也能读取。属性不可赋值，方法名优先于同名服务属性。

`resolve()` 接收服务名到布尔值的表：`true` 必需，`false` 可选。必需依赖缺失时返回 `nil` 和含已排序服务名的错误；否则返回只读视图，属性绑定本次解析得到的实现，未声明或缺失的属性返回 `nil`。显式隔离后，该属性改查所选域，即使沿用同一标签。快照不会刷新，也不增加持有关系；未持有的实现退场即无法再读。Fiber 清理完毕后，其 Context（含派生视图）的服务查询返回 `nil`，`resolve()` 返回 `inactive_context`。

### Fiber 激活和卸载

```lua
local Context = require("cordis.context")
local Fiber = require("cordis.fiber")
local root = Context.new()
local consumer = Fiber.new(root, { tools = true }, function(ctx)
    return function() assert(ctx.tools == "工作区工具") end
end)
assert(consumer.state == "pending")
local remove, issue = root:provide("tools", "工作区工具")
assert(issue == nil and consumer.state == "active")
local settled, cleanup_issue = remove()
assert(settled and cleanup_issue == nil and consumer.state == "disposed")
```

`Fiber.new(context, inject, setup)` 注册一轮激活；尚缺依赖时保持 `pending`。`setup(ctx)` 可返回一个清理函数或 `nil`；`Fiber.of(ctx)` 可在回调内取得自身句柄，无所属 Fiber 则返回 `nil`。Fiber 进入 `active` 后才公开其服务；已有的可选依赖与必需依赖一样持有，缺失的可选依赖不会阻断激活，也不会在之后补入。由 Fiber Context（含派生 Context）创建的子项归父项所有。

`ctx:effect(setup)` 仅在所属 Fiber 启动或活跃时执行；回调返回一个清理函数或 `nil`，返回的句柄可提前撤销。注册回调失败会使整个所属 Fiber 退场并回收已归属资源；不可逆副作用或尚未交出清理函数的资源仍由插件负责。`ctx:provide()` 也归入该 Fiber；无 Fiber 的 Context 注册则由调用方持有撤销句柄。撤销单项服务或卸载提供方时先停止向新依赖者提供实现，按依赖逆序结算子项和依赖者，再逆注册顺序清理自身。已持有的注入在依赖者清理期间仍可读；清理尝试只执行一次，即使报错也继续。相互独立的依赖分支不保证顺序。

同一根由发起入口的 Lua 协程驱动，初始化和清理均可挂起；恢复后继续结算。另一协程在此期间可查询，但同根生命周期修改会报错，独立根不受限制。同协程重入可请求撤销或卸载，未结算时返回 `false`，不会等待自己；当前回调（含其随后返回的清理函数）交回控制后才清理。`true` 表示已结算，不代表清理成功。最外层入口用第二返回值给出 `fiber_lifecycle_failed`，其中 `failures` 保留每项的 `fiber`、`phase`（`setup`、`effect`、`cleanup`）与 Lua 原始 `cause`；一次操作唤醒的其他 Fiber 的失败也在此报告。调用参数错误仍抛出。

Fiber 本身不判断装配是否就绪。提供方退出会卸载其依赖者；之后重新提供同名服务不会自动重启旧 Fiber。Fiber 不支持并发同根修改，也不能收回 Lua 局部变量中缓存的服务对象。不得关闭或遗弃挂起的生命周期驱动协程，否则该根不能继续修改。

### 事件注册与分派

```lua
local Events = require("cordis.events")
local fiber = Fiber.new(root, {}, function(ctx)
    Events.on(ctx, "格式化", function(text, next)
        return "[" .. next() .. "]"
    end, { prepend = true })
end)
assert(Events.waterfall(root, "格式化", "报告", function() return "报告" end) == "[报告]")
assert(fiber:dispose())
```

`Events.on(ctx, name, callback, options)` 只接受启动或活跃的 Fiber Context，通过 `ctx:effect()` 持有监听器。事件名为非空字符串；默认按注册顺序调用，`prepend = true` 插到最前。分派接收 `(ctx, name, ...)`，回调只接收透传参数。没有显式谓词时，同根同名监听器都可进入；隔离同名服务不会改变事件准入。

`ctx:with_event_filter(predicate)` 派生事件接收者；谓词在分派时接收 `(receiver, listener_context)`，以 Lua 真值决定是否接纳。`global = true` 跳过谓词，但不跨根。扩展、隔离和解析保留谓词，`with_event_filter(nil)` 清除它。若过滤与服务域有关，谓词可调用 `receiver:shares_scope(listener_context, service_name)`，该方法并不要求服务已经提供，也不会按事件名推断服务键。

各次分派固定候选顺序；监听器必须在分派开始时和实际进入前都归属活跃 Fiber，途中新增不加入，卸载或手动撤销立即阻止后续进入。手动撤销先移除注册项，再结算 effect；即使结算延期或报错，也不会重新开放准入。已进入的回调及其等待中的句柄不取消，也不延长 Fiber 或依赖服务的寿命。

`emit`、`bail`、`waterfall` 在调用者协程同步调用回调，不驱动返回的协程句柄；回调直接 `yield` 会挂起调用者。`bail` 把句柄本身视为有效值。`serial`、`parallel` 在工作协程执行回调，可接管首个返回值中的一个挂起协程句柄；句柄不能交给多个监听器或外部驱动，其结算值不会被递归接管。`serial` 在当前项结算后才进入下一项；`parallel` 按顺序启动，并逐轮恢复尚未结算的项。工作协程的 `yield` 只让出执行机会：不转发挂起值，不传入恢复值，不接宿主 I/O，也不提供超时或强制取消。不合作的监听器可阻塞分派。同根 Fiber 生命周期正由其他协程结算时（包括正在发起分派的调用者），工作协程修改该根仍会报错。

`emit` 忽略监听器返回值；`bail` 和 `serial` 跳过 `nil`、`Events.null` 与 `false`，接受 `0` 和空字符串。`waterfall` 把最后一个函数作为最内层，监听器按外到内接收各自的 `next()`；不调用就不推进，保存后显式调用仍只允许一次，并重新检查后续准入。它返回外层回调的返回值，不隐式替换为内层结果。

`emit`、`bail`、`serial`、`waterfall` 原样抛出失败；`parallel` 等全部已进入项结算，抛出 `{ code = "event_parallel_failed", name, failures }`，`failures` 按调用顺序保留 Lua 原值，使用 `failures.n` 计数（错误可能为 `nil`）。错误协程会关闭并运行待关闭变量，保留首次失败值，关闭时的次生失败不替换它。重复接管或接管非挂起句柄报告 `event_invalid_handle`。

### 本地装配与显式更新

```lua
local Loader = require("cordis.loader")
local loader = Loader.new({
    plugins = { greeting = {
        validate = function(text) return type(text) == "string", "问候语必须是字符串" end,
        setup = function(ctx, text) ctx:provide("greeting", text) end,
    } },
    bundles = { base = { { op = "add", id = "greeting", plugin = "greeting", config = "你好" } } },
    profiles = { backend = { bundles = { "base" } } },
})
assert(loader:update({ profile = "backend", caller_overlay = {
    { op = "replace", id = "greeting", plugin = "greeting", config = "欢迎" },
} }))
assert(loader:step())
assert(loader:run(function(ctx) return ctx.greeting end) == "欢迎")
```

`Loader.new(catalog)` 独占一个根 Context，初始不可用；目录由受信 Lua 调用方维护，不解释插件名为模块路径。插件是 `{setup, inject?, validate?}` 声明，`setup(ctx, config)` 服从 Fiber 的注册和清理规则，未传 `inject` 则不声明依赖。`validate(config)` 只校验不执行副作用，不得挂起或重入 Loader；接受返回 `true`，拒绝可返回 `false, cause` 或抛错。

`update({profile, user_overlay?, caller_overlay?})` 从空列表重建候选：按 profile 的 `bundles` 列表叠加，再应用该 profile 的 `overlay`、用户层和调用方层。不在上次请求结果上递增应用。每层都是有序操作列表；`add` 新增 ID，默认追加，可用 `before` 锚定当时已存在的 ID；`replace` 在原位置换整条插件与配置，省略 `config` 即传 `nil`；`remove` 删除已存在的 ID。同层不能重复操作同一 ID，profile 不能重复引用 bundle。未知 ID、锚点、插件、bundle 或 profile，非法记录及最终候选中的无效配置均返回 `nil, {code = "invalid_assembly", layer, index?, cause}`，不卸载旧实例。被上层替换或删除的配置不调用校验。配置仅接受有限数值、布尔、字符串、普通无环表或 `nil`，表键为非空字符串或正整数；按值快照，不保留表共享身份。插件初始化和校验各得一份配置副本。

```text
解析校验 → 关闭准入 → 排空已接纳操作 → 卸载受影响 Fiber → 激活候选 → 恢复准入
   └→ 无效则保持现状                       └→ 不可用        └→ 回收候选 → 不可用
```

`run(callback, ...)` 是唯一业务准入，回调接收根 Context，允许在当前协程挂起；原样返回值或重抛错误。调用方须在回调内等完使用本代插件的工作，不得在租约外使用缓存的 Context、服务或监听器，也不得从回调直接修改 Loader 所管理的 Fiber。回调返回、异常或协程显式关闭后释放租约。`update()` 通过校验并返回 `true` 后，`run()` 拒绝新输入；旧操作可继续读旧代直到租约全部结算。关闭租约不会隐式推进更新。暂停期间再次 `update()` 或新 `run()` 返回 `nil, {code = "update_in_progress"}`。

`step()` 有未结算租约时立即返回 `false, {code = "operations_pending", count}`，由调用方在相关操作结算后再调用；没有更新返回 `nil, {code = "no_pending_update"}`。排空后在本次调用的协程卸载并激活；若 Fiber 回调挂起，须恢复同一协程，不能关闭或弃置它。此时其他 `step()` 返回 `update_in_progress`。调用方不能在仍持有租约的操作里等待更新完成。

删除或改变插件名、初始化函数、注入声明、配置值的条目退场；Fiber 按实际持有关系先卸载依赖者，再释放提供方。仍活跃的无关项保留身份；缺失的可选依赖不会因为新增提供方而回填。候选顺序用于注册需激活的条目，不能重排保留 Fiber 已注册的效果。未声明依赖的动态服务查询不形成卸载关系。

`step()` 成功返回 `true`；失败返回 `nil, issue`，之后 `run()` 返回 `assembly_unavailable` 并附带失败原因。缺服务或依赖循环使候选未就绪，返回 `assembly_not_ready`，列出未就绪条目及缺失的必需服务名；动态注册不预声明服务提供方，因此不区分缺提供方和循环。激活失败返回 `assembly_activation_failed`，其中 `trigger_id` 是触发该次 Fiber 结算的条目；`cause` 保留 Fiber 错误。本次新注册全部按 Fiber 生命周期撤销，回收错误另列 `cleanup_failures`。旧项清理失败返回 `assembly_retirement_failed`，保留清理原因，不启动候选。两类失败均不回退；保留仍活跃的无关项，等待显式提交修正。插件仍须对未交给 Fiber 的资源负责。

与上游不同，本地只处理扁平 Lua 内存数据和显式更新，不加载文件、嵌套 preset、npm／JS、可变引用或自动监听重载；不声明这一入口与上游发布入口等价。Context/Fiber 作用域和事件仍由插件通过原有接口使用。

在仓库根目录对 `context`、`fiber`、`events`、`loader` 分别运行 `LUA_PATH='lua/?.lua;;' lua5.4 tests/unit/test_<模块>.lua`，并用 `luac5.4 -p lua/cordis/*.lua tests/unit/*.lua` 检查语法。这些是内部单测，不代表 pytest 产品锚点、公共装配入口或发布验收。

后续插件模块返回声明与闭包；工具入口是可重新加载的模块导出，不传递 VM 间闭包。宿主能力和远端提供方交互通过 Lua 协程挂起与恢复；不会把 Python 对象交给脚本。

### 核心思路

**保留 DSH 的插件模型，不移植 JS 的写法。** Cordis 是运行时：Context、Fiber、事件与 Loader。业务是跑在上面的组件。Lua 复刻 Cordis 语义；新能力只作为插件条目加入组合，不改 `lua/cordis/`。Python 负责嵌入、事件循环、子进程、SQLite 事务、凭据和权限执行等平台原语。受信业务插件可请求这些原语，但必须通过服务声明和生命周期注册；装配缺失时不启用 Python 兜底逻辑。

### 分层与组件

```text
嵌入 Python／CLI／TUI → 应用接口 → Loader
                                      ├→ Cordis（冻结：Context / Fiber / 事件 / 装配规则）
                                      └→ 插件图（可替换组件）
                                            ├→ 轮次、模型、工具、授权
                                            ├→ 会话、持久化、子代理与提示词
                                            └→ 执行模块 → 独立工具 worker
Lua 服务 → 受控桥接 → Python 平台原语
上游提交差异 → 逐项处置 → 审计水位候选
                         └→ 实际入口对照 → 发布水位候选（单轮文本）
```

Lua 控制 VM 按应用实例隔离，只装载受信编排插件，运行短时、可协作挂起的控制逻辑；用户工具执行进入独立 worker。`ctx`、服务对象、容器事件和授权决定留在控制面，执行 worker 仅获得本次调用的受控能力。新 worker 加载已选插件代际；回收 worker 不销毁控制 VM。受信控制插件若不合作，进程内宿主不承诺强制回收单个控制插件。Lua VM 或独立进程均不是系统级沙箱。

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 服务与作用域 | 根 Context 与插件子 Context 按服务键解析可见提供方；`isolate(name, label)` 只隔离指定服务，同名同标签可共享隔离域，域内未注册时不回落。必需 `inject` 未满足不激活；首版装配无法就绪时报告缺失或循环 | 通过同一插件图实现替换和子代理工具隔离，不绕回全局工厂 |
| Fiber 与副作用 | Fiber 拥有服务、监听器、注册项和子 Fiber；激活失败撤销本代已生效注册；先撤销准入并等待依赖者完成卸载，再释放提供方；每项 disposer 只执行一次 | 避免半注册或已释放依赖继续处理工作；不是简单的插件列表 |
| 事件 | 复刻[源码分派](../../../deepseek-harness/vendor/cordis/src/events.ts#L187-L265)：`emit` 按顺序调用、不等待结果；`bail` 同步短路，`serial` 依次等待并短路；两者跳过 `nil`、显式空值和 `false`，但接受 `0` 与空字符串。`parallel` 等全部监听器结算并汇总失败；`waterfall` 只允许一次 `next()`，不调用即短路。保留作用域过滤与前插顺序 | 保持策略、拦截和观察的区别，不依赖 Lua 的真假值隐式判断 |
| 装配 | `profile` 选择有序 `bundle`，再应用 profile、用户、调用方 overlay；条目 ID 稳定，替换以条目为单位；配置为类型化数据，计算逻辑放 Lua 插件，不解释 `!!js` | 上游变动可以按装配位置对账，不复制 JS 表达式执行器 |
| 更新 | 先解析并校验候选装配，再暂停接单；已接纳轮次只用旧代际，排空或经取消结算后才卸载受影响 Fiber 并激活新代际。期间新输入明确返回更新中；新代际激活失败即撤销其注册，受影响装配保持不可用，等待显式修正 | 避免轮次跨代及独占资源重入；配置可撤销不等于任意时刻热切换，自动监听不属于首版 |
| 安全与事实 | 可信插件定义策略，授权和存储不变量由宿主原语强制；重放只读存储，模型可见输入先记账；Lua 工具执行不得借本次许可跨域操作 | 更换提供方也不能取消事务、审计或执行边界 |

### 上游同步与发布

以 [插件映射](../upstream/dsh-port-map.md) 固定上游提交和插件身份。每次同步检查源码、公开配置、profile 装配、事件和测试夹具；对新增、变更、移除记录处置、影响、证据和适用范围。对标行为使用同一输入夹具及规范化断言，分别运行上游实际 profile 与本地发布 CLI 或嵌入接口；只忽略明确无语义的随机标识与时间，不抹掉调用顺序、终态、权限、失败或重放差异。审计水位只表示变更已逐项核对；发布水位要求承诺范围内的变更完成移植并通过行为对照。未移植或有意不同的行为从不计入等价覆盖，不能用提高审计水位代替发布验收。

[本地同步门禁](../upstream/dsh-port-map.md#本地对账与轨迹输入)生成待核清单并检查处置覆盖，只报告候选结果，不写水位。静态轨迹匹配只计为内部对照。`release` 必须在同一次运行中，用显式选定的候选提交构建件和已安装 CLI 重新采集证据。首个门禁行为 `single_text_turn` 仅覆盖 [AC-PL-020](../../tests/contracts/plugins_contract.md) 约定的用户输入、助手正文与成功终态顺序；只有该行为且轨迹与本次采集一致才可计入验证。其他承诺行为没有专用实时采集器时保持阻断。构建来源和承诺范围须由维护者独立核实；不以 JSON 自报的路径、命令或状态代替验收。

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| Python 固化轮次、权限和存储，Lua 只写工具 | 新上游能力无法按插件映射和替换；首先违背移植目标 |
| 逐行翻译 TypeScript 与配置表达式 | 复制语言机制却不能证明服务生命周期及事件语义一致 |
| 用运行时热重载代替上游同步 | 前者更新已安装插件，后者需要版本、差异和行为证据 |
| 为新增业务改 Context、Fiber、事件或 Loader | DSH 的扩展面是插件；改 Cordis 会使全部组合与上游对照同时失效 |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 删除 provider 后不能借隐式实现继续运行；依赖者卸载完成前不得销毁其 provider |
| 不变量 | 上游覆盖状态与验证证据同行；未覆盖和预期差异不能标为行为等价 |
| 不变量 | `lua/cordis/` 只复刻 Cordis 行为；插件通过组合条目 `add`／`replace`／`remove` 接入，激活依赖 `inject` 就绪而非条目书写顺序 |
| 约束 | 用最小业务切片验通 Cordis 语义，再扩插件覆盖；未承诺完整上游功能均已移植 |

## 评审记录

| 日期 | 评审结论 | 备注 |
|---|---|---|
| 2026-11-24 | 规划纠偏 | 首要诉求是 Cordis 移植和持续同步，不是 Python 固定框架的 Lua 扩展 |
| 2026-11-27 | 按现码复核 | Cordis 为冻结运行时；加功能只走插件组合。本地 llm 尚未分发瀑布事件，不能按发送前改写请求来对齐 DSH |
