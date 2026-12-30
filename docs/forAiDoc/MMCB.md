# 跨模块通讯总线（MMCB）

> 状态：契约
> 代码入口：`src/aris/core/bus/`（内核）、`src/aris/service/`（契约声明）
> 事实查看：`aris services list`

MMCB 是 **Multi-Module Communication Bus** 的文档与讨论用名（`M²CB` 只作展示别名）；
代码中不出现 MMCB 字样，仍用中性的 `bus`、`Service`、`Event`、`provide` 等词。
本文是本项目跨模块通讯的唯一权威契约；具体服务清单以 `aris services list` 为准，本文不维护服务表。

## 1. 定位与边界

- **单进程**：所有模块在同一个进程内，跨模块服务调用与事件通知都经过总线；模块之间禁止直接 import。
- **只承载通讯**：总线是服务契约、绑定、调用与事件分发的唯一入口，同时保留轻量调用审计。
- **不走总线**：对象构造 / 依赖注入、同模块内部调用、纯类型引用（如 `Message` / `ToolSpec`）、CLI 组装根。
- **明确不做**：依赖注入容器、插件系统、服务发现、版本协商、异步事件总线、消息队列、重试 / 死信、跨进程通讯、内部 HTTP 化、分布式追踪、持久化审计。
- `serve` 是唯一组装根与启动器；各模块自身仍是自治的，模块开关、部分启动与降级语义见 `SERVE.md`。

## 2. 服务命名与契约命名空间

- 契约声明放在 `src/aris/service/` 下的模块树中；**相对该包的模块路径 + 函数名自动等于服务路径**，不手写服务名字符串。
  新增服务只需在 `src/aris/service/` 增加声明并在归属模块 `register()` 绑定，不改动 `core`。
- 路径全部小写、点分、模块优先：第一段是归属模块或基础域，例如
  `memory.entries.search`、`store.connect`、`behavior.loop.run`、`core.llm.deltas`、
  `core.http.request`、`core.config.items`。
- `core` 归属核心基础设施服务（LLM、audit、http、config）；`behavior` 归属工具、loop、skills、search 与 mcp；
  `system.restart` 是跨模块系统动作的唯一保留例外。
- 工具声明统一放在工具域下：`behavior.tools.<provider>.ai_tools`。
  一次声明返回 `list[ToolSpec]`，可包含多个工具；`<provider>` 是该声明的提供模块，工具契约的提供方按该段归属，
  不由路径首段 `behavior` 决定。内置工具不经过总线，仍由 behavior 内部注册。
- 契约模块在运行期只允许依赖标准库与 `core` 基础设施；业务类型只能经 `TYPE_CHECKING` 引用，不得 import 业务模块。
- 函数与子模块同名冲突（同一路径既想当服务又想当命名空间）收进子模块解决：例如 `memory.libraries` 归为 `memory.libraries.list`，
  `inference.embed` 归为 `inference.embed.run`；只在冲突或路径必须表达层级时改名。

## 3. 服务契约与绑定

- 一个服务是一段被 `@service` 装饰的类型化函数声明，签名即契约；声明成为 `Service[**P, R]` 对象：

  - `service.<路径>(...)`：直接调用已绑定实现；参数、关键字、返回值类型由声明推导；
  - `service.<路径>.bind(impl)`：绑定实现；`impl` 必须与声明签名一致（由静态类型检查保证）；
  - `service.<路径>.bound`：该服务当前是否已绑定，用于显式可选能力判断；
  - `service.<路径>.override(impl)`：仅测试使用的上下文管理器，临时替换实现并在退出时恢复。

- 幂等与冲突：
  - 同一实现对象重复 `bind` 视为幂等；
  - 已绑定不同实现时再次 `bind` 直接抛错，不静默覆盖；
  - 只有 `override` 允许测试临时替换，进入与退出都必须恢复原绑定。
- `@service` 的声明签名必须完整标注参数与返回值；`Any`、无参数泛型、隐式可选都不允许出现在契约签名中。
  结构化数据优先用 `TypedDict`（JSON 形态）或 dataclass（行为 / 领域对象）；枚举用 `StrEnum` / `Literal`。
  第三方或动态 JSON 边界先归一为明确的类型 / 类型别名，再进入契约。`**kwargs` 不得以裸 `Any` 出现在契约中。
- 契约路径由声明模块和函数名生成，并校验唯一；不允许两处声明同一路径。
- 声明文件只定义契约与纯类型；不为声明产生任何注册、连接、文件或配置副作用。

## 4. 注册与生命周期

- **只有组装根或模块自有注册入口可以 `bind`**：`serve.assemble()` 按模块开关 import 所有者模块并调用模块 `register()`，
  或由组装根在运行时对象建好后显式绑定（如 LLM 引擎、工具注册表 / loop 的实例服务）。
- 业务类构造器、普通 import、WebUI 路由、CLI 命令都不自行绑定服务；`core` 自身的基础服务也必须在
  `serve.assemble()` 所在流程显式注册，不依赖 import 副作用。
- `serve.assemble()` 开始时重置总线（服务绑定、事件订阅与装配状态），再注入本次实际装配的模块集合；
  重复装配不会累积订阅，也不会残留已关闭模块的服务。
- 每个模块声明自己必需的契约集合；`serve` 的 services 步骤在装配完成后统一核验，缺项记 fatal / required 错误，
  并指出缺失路径、提供模块与装配状态。模块关闭时其契约保持未绑定，不报装配错误。
- 进程内每个契约只有一份实现（单槽）；需要多实例 / 场景差异时由调用方显式传参，不建立多实例注册表或作用域。
- `reset()` 与 `services()` 是生命周期 / 诊断入口，不用于业务调用；`services()` 返回已声明的契约路径、提供方与绑定状态，
  供 CLI / doctor / 测试使用。
- 测试通过 `reset()` 与 `override()` 隔离，不直接修改总线内部字典或订阅表。

## 5. 缺失、调用与报错

- 对未绑定契约的直接调用一律抛 `ServiceMissing`，不返回 `None`、不回退到宽松模式。
- `ServiceMissing` 必须说明：服务路径、提供模块、当前状态（尚未装配 / 模块已关闭 / 模块已装配但契约未绑定）与修复提示。
- 取消旧的三态缺失推断与 `has_service` 预探测；可选能力在调用点显式写 `if service.<路径>.bound:`，
  必需依赖直接调用，让装配缺陷在原地显式失败。
- 绑定实现内部抛出的异常原样透传；调用审计记为失败，不吞异常、不改变业务异常类型。
- 契约名字拼错由路径 / 类型检查发现，不在运行期靠模糊匹配兜底；`ServiceMissing` 不再承担拼写纠错职责。

## 6. 事件

- 事件也是类型化契约：以 `@event` 声明函数签名，成为 `Event[**P]` 对象；声明路径同样由模块路径 + 函数名自动生成。
- 发布：`service.<路径>.emit(...)`，参数与事件声明一致；订阅：`service.<路径>.subscribe(handler)`，handler 签名同样受类型检查。
- 事件在发布方线程**同步**分发；订阅者异常逐个隔离并记录 warning，不影响其他订阅者与发布方。
  慢任务由订阅者自行移出热路径，总线不提供异步队列 / 重试 / 死信。
- 同一个 handler 对同一事件只订阅一次；`reset()` 清空全部订阅。无订阅者的事件是合法的空操作，但审计仍记录发布。
- handler 的返回值一律忽略，不向发布方回传；分发按订阅顺序同步进行，无优先级。
- 事件分发期间不得调用 `reset()`：`emit()` 在锁外复制订阅者列表后逐个调用，分发中重置会清空运行期状态，
  导致后续订阅被丢弃且发布方无从察觉；重置须在分发结束后进行。
- 只保留有契约的发布点：`chat.turn_finished` 由 chat 发布、memory 订阅；`system.freeze` / `system.thaw` 作为备份冻结屏障契约保留
  （当前无订阅者，S11 autorun 将订阅）；`mcp.tools_changed` 与设置页的假 `audit.event` 不再存在，
  需要记审计的地方直接调用审计接口。

## 7. 审计

- 每次已绑定服务的调用、每次事件的发布都记录一条审计：类型（call / event）、契约路径、耗时、成功与否；
  事件额外记录订阅者数量。审计失败不影响业务调用。
- 审计只存元数据，不记录参数正文与返回值内容；环形缓冲与保留规模由配置决定，查询继续通过
  `core.audit.recent` / `core.audit.summary` 契约服务向 WebUI 提供。
- 审计是轻量调用流水，不是分布式追踪、采样系统或持久化日志。

## 8. 模块与服务归属

- 模块开关决定是否装配并绑定该模块的契约；模块自身通过 `register()` 或组装根显式绑定，关闭模块不产生任何绑定。
- `mcp` 属于 behavior 的工具子系统：代码归 `src/aris/behavior/mcp/`，不再是独立可关模块，也不再拥有独立 `mcp.*` 服务命名空间。
  对外只保留 `behavior.mcp.status` 与工具声明 `behavior.tools.mcp.ai_tools`；`mcp.call_tool` 与 `tools.sync_generation`
  改为 behavior 内部调用，`mcp.tools_changed` 删除；`<data>/config/mcp.toml` 路径不变。
- 本地聊天模型链路通过 `inference.chat` 契约服务连接 `inference` 与 LLM 引擎，由 `inference` 在装配期绑定；
  该契约是 S5 / S7 本地 provider 可用性的组成部分，不以字符串占位存在于代码中。
- `config.items` 作为 `core.config.items` 核心契约在装配期显式注册，即使所有模块关闭也能列出全部配置项元数据；
  WebUI 与测试不再自行 import 配置注册表来触发注册副作用。

## 9. 验证与守门

- 契约声明、实现绑定与调用点都进入全仓 mypy 检查；`Service` 的 `ParamSpec` 类型保证绑定时的实现签名与声明一致。
- 守门测试至少覆盖：路径唯一与自动派生、未绑定缺失分类、重复绑定 / 幂等、`override` 恢复、`reset` 隔离、
  事件去重与异常隔离、审计成功失败、模块关闭 / 装配缺项、契约模块不运行期 import 业务模块、
  `behavior.tools.<provider>.ai_tools` 收编、旧字符串总线 API 在源码中零引用。
- 现行字符串服务 API（`provide(name, fn)` / `call(name)` / `has_service(name)` / `emit(name)` / `subscribe(name)`）
  在本契约落地时同批删除，不留兼容层或新旧双轨；旧 CMCB 文档在完成后归档为 `CMCB-archive.md`。
- 验收以全仓 mypy、`bash scripts/check.sh`、`aris serve --dry-run`、真实启动冒烟以及 CLI / WebUI 关键路径为准。
