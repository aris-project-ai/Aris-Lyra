# S1 契约与地基

> 状态：已完成（2026-11-29；T1–T8 全部落地并验收）
> 归档：`v1.0.0` 大体完成、`S14` 之前再移入 `docs/archive/`（当前留在 `docs/process/v1/` 供后续批次引用）。
> 契约：§6 的问题已答；2026-11-07 方案 D 落定；2026-11-11 补 T7 CMCB 缺失三态；
> 2026-11-22 补 T8 serve 部分启动与 WebUI 端口 fallback，见 `docs/forAiDoc/SERVE.md`
> 代码入口：`src/aris/infra/`（config_items / components / toml / settings / branding）、`src/aris/i18n/`、`src/aris/behavior/registry.py`、`src/aris/core/bus.py`、`src/aris/cli.py` → `src/aris/cli/`（S1 后 CLI 拆分）
> 事实查看：`config.items`（总线服务）、`aris config list`、`aris components list`、`aris tools list`
> 上游契约：`docs/process/v1.0.0-plan.md` §3.3（配置项元数据）、§3.7（CMCB 缺失三态）、§3.8（外部组件清单）、§4.13（工具开关）、§4.17（i18n）、§4.18（品牌）

## 1. 一句话

把**后面每个批次都要踩的五样地基**立起来：配置项元数据（设置页 / CLI / 文档共用一套事实）、
外部组件清单（PG / embedding 的版本与校验值集中一处）、i18n 基建（新文案一律走 `t()`）、
工具开关（`ToolSpec.enabled` 接到配置与 CLI）、CMCB 缺失三态（服务缺失按模块装配状态分级，
装配 bug 不再伪装成「服务不可用」）。这一批**不做设置页、不做写回、不做前端**——那些在 S8。

## 2. 出口条件（DoD）

| # | 验收 | 命令 / 判据 |
|---|---|---|
| 1 | 模块启用与否，配置项**都能**被列出；键名唯一、默认值来自代码 | `config.items` 返回被关闭模块的项并标注；`as_dict()` 可 JSON 序列化 |
| 2 | 元数据与代码不漂移 | `tests/test_config_items.py` 全绿（覆盖 / 唯一 / 默认值） |
| 3 | 新文案都能走 `t()`，切换语言生效 | `ARIS_LANGUAGE=en aris info` 输出英文（`doctor` 自身行同理；模块探针行 S1 不翻）；缺 key 回退 `zh-CN` 并记 DEBUG |
| 4 | 工具开关能持久化并影响工具面 | `aris tools list` 显示启停；关掉的工具不出现在 `definitions()`，`tools.execute` 拒绝 |
| 5 | 品牌只在一处 | `grep -rn "Aris Lyra" src/ pyproject.toml` 只剩 `branding.py` 与 `pyproject.toml` 的 `description`（模板渲染点、`*.egg-info/` 构建产物除外） |
| 6 | 外部组件版本只在一处 | `grep -rn "bekko-embedding" src/` 只剩 `infra/components.py` 与 `seed/config/store.toml`（种子模板的用户默认值，不是版本常量）；`store/bootstrap.py` 里无版本 / 校验常量；`aris components list --json` 可解析；**S1 不钉 `BEKKO_A25M` 唯一、不定死 384**；**当前 Bekko 将要被 Granite R2 取代，`S5` 切 `inference` + Granite + `Bekko provider 退役` + 重命名 + 影子表重建，`S1`/`S5` 不冲突** |
| 7 | 全检通过 | `bash scripts/check.sh` |
| 8 | 关闭模块的 import 不产生注册副作用 | `tests/test_import_isolation.py`：import `aris.store` / `aris.knowledge` / `aris.mcp` / `aris.webui` / `aris.character` / `aris.behavior` 后，`services()` 不含这些模块的服务；`knowledge` 迁移未登记 |
| 9 | 缺服务按三态分级 | `tests/test_bus_missing.py`：模块没装 → `None`；已装却缺 / 前缀拼错 → `ServiceMissing`；未注入装配集 → `None` |
| 10 | `required` 失败不阻断后续启动，收尾后退出 1 | `tests/test_serve.py`：`store.db` 失败时 WebUI 仍尝试拉起；`--dry-run` 只探针、不取锁 |
| 11 | 端口被占自动顺延并写 `webui.json` | 占住配置端口后启动，`/api/health` 从新端口可访问；正常退出后文件消失 |

## 3. 任务

### T1 配置项元数据

> 状态：已落地（2026-11-29）。`infra/config_items.py` + 顶层 `config_registry.py` +
> `config.items` 总线服务 + 各模块 `register()`；`tests/test_config_items.py`、
> `tests/test_import_isolation.py`。

**新增** `src/aris/infra/config_items.py`：

- `Item(...)`：只写「额外语义」（`section` / `control` / `apply` / `required` / `auto_empty` /
  `secret` / `hidden` / `advanced` / `experimental` / `min` / `max` / `step` / `pattern` /
  `condition` / `options` / `collapsed`）；
- `config_file(filename, *, scope, exclude=())`：登记「配置类 ↔ toml 文件」，类定义处装饰；
- `iter_items()`：键名、类型、默认值、选项全部从注解与字段推导（`Annotated` 里的 `Item` 可选）；
- `ConfigItem.as_dict()`：给 `config.items` 总线服务 / 前端用（Path / Enum 转 JSON 安全值）；
- `load_all()`：按**固定清单** import 各配置模块，**不看模块开关**（要求 1 的前提）。
  只做 import，不跑 serve 步骤、不连库。
  - **清单放顶层 `src/aris/config_registry.py`**（2026-11-07 定）：`infra/config_items.py` 只留机制
    （`Item` / `@config_file` / 注册表 / `iter_items` / `CATEGORY_MAP`），不能反过来 import 业务模块
    （AGENTS §4）；也不能靠 `serve.assemble()`——它尊重模块开关，关掉的模块根本不会 import。
  - **注册改显式（2026-11-07 定，方案 D）**：可关模块的 `__init__.py` 只做定义 / re-export，
    **不** `provide()`、**不** import `migrations`；`provide()` 与迁移登记收进模块级 `register()`，
    由 `serve.assemble()` / `cli.main()` 按模块开关显式调用。`load_all()` 只 import
    `<module>/conf.py`，不会把关闭模块的服务 / 工具 / 迁移带进来。
    - 覆盖：`store` / `knowledge` / `mcp` / `webui` / `character` / `behavior`（`skills` 服务）。
      `core` 是常驻基础设施，不受模块开关控制，保持 import 即注册。
    - `serve/steps.py` 的 `REQUIRED_SERVICES` 仍从包 `__init__` 读；`serve.assemble()` 负责
      import 后调用 `register()`。
    - 代价：`tests/test_store.py::test_store_services_registered` 改成显式 `register()`；
      AGENTS §6 与 `docs/forAiDoc/CMCB.md` 的注册约定同步更新。
  - **剩余要求**：包 `__init__` 仍会拉重依赖（FastAPI / LLM engine / TUI），单进程全量 import
    实测约 +0.5~0.8s；S1 只要求不连库、不联网，不优化这部分耗时。
  - 防漂移：AST 测试扫 `@config_file(` 的宿主模块，必须都在 `CONFIG_MODULES` 里。

**声明形态**：元数据**贴在 dataclass 字段上**（`Annotated`），默认值就是 dataclass 默认值，
不在别处再抄一份。对比 AstrBot 的 `CONFIG_METADATA` + `DEFAULT_CONFIG` 两棵树——它要渲染任意
嵌套结构，多一份默认值值得；我们已把结构化配置分出去（走专用页面），不需要为嵌套付漂移成本。

```python
from typing import Annotated

from aris.infra.config_items import Item


@dataclass
class SearchConfig:
    results_count: Annotated[int, Item(section="search", min=1, max=20)] = 5
    timeout_seconds: Annotated[float, Item(section="search", min=1.0, max=120.0, step=0.5)] = 15.0
```

**`Item` 字段**（`—` = 自动推导）：

| 字段 | 默认 | 说明 |
|---|---|---|
| `key` | 自动 | `<toml 主名>.<字段名>`（嵌套表加前缀）；CLI / 前端 / 审计共用这一个 id |
| `file` / `scope` | 自动 | 由「dataclass ↔ 文件」注册表给出；`scope` **按文件**定（profile / global，见 `v1.0.0-plan.md` §3.2） |
| `type` / `default` / `choices` | 自动 | 类型从注解推；注解是 `StrEnum` 就直接出下拉 |
| `label` / `desc` | 自动 key | `config.<key>.label` / `.desc`；文案进 `locales/`，代码里不写中文 |
| `category` / `section` | 见分类映射 / — | `category` 是分类 tab（默认取文件→tab 映射，`v1.0.0-plan.md` §3.3「分类 tab」），`section` 是 tab 内的小标题 |
| `control` | 自动 | `text / textarea / number / switch / select / path / color`，可手写覆盖 |
| `apply` | `restart` | `hot` 仅在**属主模块提供 `reload()`** 时允许，否则一律 `restart` |
| `required` | `false` | 留空即错误（走配置项字段语义） |
| `auto_empty` | `false` | 留空 = auto（请求里不传该字段） |
| `secret` | `false` | 前端脱敏显示 |
| `hidden` | `false` | 永不进通用设置页（如 `mcp` 超时字段），CLI 仍可见；**不等于高级参数** |
| `advanced` | `false` | 高级参数：默认隐藏，模块级「高级」开关打开后渲染（S8 消费）；与 `hidden` 不混用 |
| `experimental` | `false` | 未成熟功能：原 tab 照常可见，并额外归入「实验室」tab（S8 消费） |
| `min` / `max` / `step` / `pattern` | — | 数值 / 字符串校验 + 控件参数 |
| `condition` | — | `{同文件另一个键: 期望值}`，不满足则整项不渲染 |
| `section_condition` | — | 段级条件，形状同 `condition`；不满足则**整个 section 不渲染**。同段字段取值必须一致，一致性由测试校验 |
| `collapsed` | `false` | 所在 `section` 默认折叠（同 section 取「或」）；只影响展示，不影响取值。**按冷门程度用，不按长度用**（`v1.0.0-plan.md` §3.3「section 划分」） |

**两条自动检查**（防漂移）：每条 item 都有 `label` / `desc` 译文，缺了测试失败；
`config.items` 返回的条目与 dataclass 字段**一一对应**，多写少写都失败。

- **tab / section id（2026-11-07 定）**：一律**英文 slug**（`chat` / `models` / `decision` / `memory` /
  `knowledge` / `storage` / `network` / `logs` / `ui`）；显示名走 i18n
  （`config.tab.<id>` / `config.section.<id>`），id 不随语言变。
- **label / desc 命名空间（2026-11-07 定）**：新增 `config` 命名空间；键用**扁平点号**
  （`config.chat.temperature.label` / `.desc`），不嵌套。
- **`condition` / `section_condition`（2026-11-07 定）**：S1 只落字段，先不接真实条件；
  等 S8 设置页真正需要成对显隐时再定义语义与测试。
- **`config.items` 总线服务（2026-11-07 定）**：S1 就 `provide`，S8 设置页只做消费；
  S1 的验收靠 `iter_items()` / `as_dict()` 与测试，不靠 CLI 子命令。
  **返回形状（2026-11-08 定）**：**扁平 `list[dict]`**，每项字段固定为
  `key / file / scope / module / module_enabled / category / section / type / default /
  control / apply / required / auto_empty / secret / hidden / nullable / choices /
  min / max / step / pattern / options / collapsed / condition`；前端按 `category → section`
  自己分组。不做后端嵌套树：分组映射已在 `CATEGORY_MAP`，再包一层只会多一套要同步的结构。
- **`webui.show_audit`（2026-11-08 定）**：`WebUIConfig` 新增布尔项（默认 `False`），
  进配置元数据；为 `False` 时侧栏不渲染审计入口（审计本身仍只在内存，见 §4.20）。

**配置类归位**：没有 `conf.py` 的模块先把配置 dataclass 抽到 `<module>/conf.py`
（已有：`store/conf.py`、`knowledge/conf.py`、`serve/conf.py`、`mcp/conf.py`），
给 `load_all()` 一个稳定的纯配置入口（包 `__init__` 仍会执行，但已无注册副作用）：

| 新文件 | 从哪搬 | 内容 |
|---|---|---|
| `chat/conf.py` | `chat/session.py` | `ChatConfig` |
| `behavior/conf.py` | `behavior/loop.py`、`behavior/search/base.py`、`behavior/tools/http_request.py` | `LoopConfig`、`SearchConfig`、`HttpRequestConfig` |
| `core/conf.py` | `core/audit.py`、`core/llm/notify.py` | `AuditConfig`、`NotifyConfig` |
| `webui/conf.py` | `webui/__init__.py` 的 `_resolve_bind` 内联类 | `WebUIConfig` |

> 搬完原模块 `from .conf import X` 即可；不保留同名再导出（避免两份）。

**§3.9 工具键（2026-11-27）**：`chat.toml` 的 `ChatConfig` / `LoopConfig` 在 S1 登记；
**S6 加时间感知三键**（`time_awareness_enabled=false` / `time_awareness_refresh_minutes=30` /
`time_awareness_show_timezone=false`）、**S7 加工具循环键**（`eager`(`wait|native|auto|manual`，
默认 `native`，`experimental` 分开项 + `tool_call_concurrency`(1,0不限,≥2，`experimental`) +
`tool_timeout_s`(120,0不限) + `tool_result_max_chars`(20000,0不限,None跟随全局)），seed 同步；
**`ToolSpec` 新增 4 字段**（`concurrency_safe`/`read_only`/`timeout_s`/`max_result_chars`，
见 §3.9、`core/tools.py`、S7），S1 只保证 `ToolSpec.enabled` 接配置，不在 S1 实现执行。

**登记表**（一个文件可挂多个类）：

| 文件 | 类 | scope |
|---|---|---|
| `chat.toml` | `ChatConfig`、`LoopConfig` | profile |
| `search.toml` | `SearchConfig`、`HttpRequestConfig` | profile |
| `audit.toml` | `AuditConfig` | profile |
| `notify.toml` | `NotifyConfig` | profile |
| `logging.toml` | `LoggingConfig`（`infra/logging.py`） | profile |
| `store.toml` | `StoreConfig` | profile |
| `knowledge.toml` | `KnowledgeConfig` | profile |
| `settings.toml` | `Settings`（**pydantic**，排除 `data_dir`） | profile |
| `serve.toml` | `ServeConfig` | global |
| `webui.toml` | `WebUIConfig` | global |
| `mcp.toml` | `McpConfig`（排除 `servers`） | global |

**表 / 数组字段**：`store.mirror`、`serve.skip`、`mcp.servers` 这类结构化配置不进通用设置页
（§3.3「通用设置页只覆盖扁平键值」）。`mcp.toml` 的 8 个超时 / 退避字段**登记 + `Item(hidden=True)`**
（2026-11-07 定）：CLI 可见，MCP 页复用同一份元数据，通用设置页不渲染。
- **`module` / `module_enabled` 归属（2026-11-29 定）**：`chat.toml` / `search.toml` → `behavior`；
  `settings` / `logging` / `audit` / `notify` / `serve` → `core`；`store` / `knowledge` / `mcp` / `webui`
  → 各自模块；`module_enabled` 取 `resolve_modules()`（`core` 恒 `true`）。
- **默认值口径（2026-11-29 定）**：元数据 `default` 严格取**代码默认**；seed 里的值只是首次播种的
  当前值（如 `chat.temperature = 0.7` 不改变元数据默认 `None` / auto）。

> **只登记 S1 时已存在的配置类**：`memory.toml` / `skills.toml` / `providers.toml` / `tools.toml`
> 随对应批次加入（落地即补进 `CONFIG_MODULES` 与本表），**不提前建空 config 类**。已提前定型、
> 但要等后续批次落地的键：`providers.toml` 顶层 `default_model` / `fallback_models`（S7，结构化、
> 不进通用设置页）、`memory.toml [retrieval]` 等数值键（S10，标 `advanced`，设置页开「高级记忆参数」
> 才渲染）、`skills.toml [import]`（S12）、`tools.toml [disabled]`（S1 T3，结构化、不进通用设置页）。
> `webui.show_audit` 属 S1，见下文。

**生效方式**：S1 没有任何模块提供 `reload()`，`apply` 一律 `restart`，不标 `hot`。

**CLI**：**不提供 `aris config items`**（2026-11-07 定）。全量元数据只经 `config.items`
总线服务给设置页；CLI 侧保留 `aris config path/list/show/validate`，精细编辑用
vim / nano / sed 直接改 TOML，不再加全量列表命令。

**测试**（`tests/test_config_items.py`）：

- 每个已登记文件都存在于 `src/aris/seed/config/`；
- 键名全局唯一（`chat.toml` / `search.toml` 各挂两个类，重点查撞名）；
- 每条都有 `type` / `default` / `control` / `apply`；
- `Annotated` 解析正确：`X | None` 标 `nullable`，`StrEnum` / `Literal` 出 `choices`；
- `load_all()` 在**没有数据库**时也能跑通；
- 模块开关全关时，`iter_items()` 仍返回全部条目；
- import 可关模块（`aris.store` / `knowledge` / `mcp` / `webui` / `character` / `behavior`）后，
  `services()` 不出现这些模块的服务，`knowledge` 迁移未登记（`tests/test_import_isolation.py`）。

### T2 i18n 基建

> 状态：已落地（2026-11-29）。`i18n/` + `locales/{zh-CN,en}/`、CLI 全量 `t()`、
> `doctor` 改 `print`、`tests/test_i18n.py`。

- `src/aris/i18n/__init__.py`：`t(key, **params)`、`set_locale()` / `current_locale()` /
  `detect_locale()`、按命名空间懒加载、缺失 key 回退 `zh-CN` 并记 DEBUG；`zh-CN` 也没有时返回 key 本身。
- **插值（2026-11-08 定）**：简单 `{name}` 占位（`str.format_map`），缺参数保留占位并记 DEBUG；
  **v1 不做复数 / 性别**，不引 ICU；将来需要时再按 `key.one` / `key.other` 约定扩展。
- `src/aris/locales/{zh-CN,en}/{common,nav,settings,errors,cli,config}.json`；`config` 是新增命名空间，
  装配置项的 `config.<key>.label` / `.desc`、`config.tab.<id>` / `config.section.<id>`（T1 用）；
  键一律扁平点号，不嵌套。
- **语言来源（2026-11-07 定，不做 `--lang`）**：
  1. 进程环境 `ARIS_LANGUAGE`（临时覆盖；`[settings]` 键本来就映射成 `ARIS_<KEY>`）；
  2. `settings.toml` 的 `language = "auto" | "zh-CN" | "en"`（**随档**）；
  3. `auto` 按 POSIX 顺序读 `LC_ALL` → `LC_MESSAGES` → `LANG`，取第一个非空：`zh` 开头 → `zh-CN`，
     其它 → `en`；**全未设置也回退 `en`**。
- **v1 的 i18n 范围（2026-11-29 定）**：**CLI 全量 `zh-CN` + `en`**（帮助 / 提示 / 错误 +
  `aris info` / `doctor`）；**WebUI 在 v1 只做 `zh-CN`**，配置项 `label` / `desc` 同理；
  所有用户可见文案仍必须走 `t()` / 资源，不硬编码，en 资源留 v1.x 补。
  zh-CN 的配置项文案在 T1 必须全填（缺 key 测试会红）。
- **`doctor` 改用 `print` 输出**（2026-11-07 定）：命令结果是用户可见输出，走 `t()`，去掉时间戳与级别；
  `loguru` 只留真正的诊断日志，日志消息**不翻**。模块探针行由 `serve/steps.py` 给出，S1 不翻。
- Jinja 注入全局 `t()` + `<html lang>` + `window.__ARIS_I18N__`（只注入当前页命名空间）→ **S2 外壳**。
- **不翻**：日志消息、LLM 工具描述、模块探针文案（§4.17 / §4.20）。

### T3 工具开关

> 状态：已落地（2026-11-29）。`seed/config/tools.toml`、`ToolRegistry(disabled=...)`、
> `aris tools list [--json]` 带状态与来源；`tests/test_tools_switch.py`。

- 种子 `src/aris/seed/config/tools.toml`（随档），**只记关闭项，缺失 = 全开**：

  ```toml
  [disabled]
  tools = ["web_search"]
  ```

- **不表达 owner**：按 owner（整个插件）开关属于插件系统（v1.1）；模块级整块关由 `modules.toml` 负责。
- `behavior/registry.py` 注册时按配置设 `enabled`；**关掉 = 移出模型工具面 + `tools.execute` 拒绝（记 warning）**。
- **从属显示**：`register_declared_tools` 探询 `<模块名>.ai_tools` 时，`spec.owner` 为空就用服务名前缀补；
  内置工具由 behavior 显式填 `behavior`。来源只读展示，**不进 `tools.toml`**。
- `aris tools list` 增加「状态（启用 / 关闭）」与「来源（builtin / knowledge / mcp / 插件）」两列；
  加 `--json`（WebUI 工具页要用，CLI ≥ WebUI）。
- `[disabled].tools` 里出现未注册的名字只记 warning、保留原值（插件 / 模块可能暂时关闭），不自动清理。
- 开关在装配（注册）时生效，S1 不提供热重载；改了 `tools.toml` 需重启。
- **不做**工具管理页（S2 外壳之后，页面在侧栏「工具」分组下）。

### T4 品牌尾巴

> 状态：已落地（2026-11-29）。`branding.py` 是唯一来源；`pyproject.toml` 的 URL
> 加注释指向它；`*.egg-info/` 为构建产物、已 gitignore，grep 验收时排除。

- `src/aris/infra/branding.py` 是唯一来源（已有 `APP_NAME` / `GITHUB_URL`）；
- 清理：`*.egg-info` 残留、模板 / 文案里硬编码的项目名与仓库地址；
- **`pyproject.toml` 的 URL 是唯一例外**（2026-11-07 定）：PEP 621 不支持动态 `urls`，它读不了
  `branding.py`；在文件里加注释指向 `branding.py`，发版前人工对一次。
- 代码标识（`import aris`、命令 `aris`、`ARIS_` 前缀、`<data>/`）**不动**。

### T5 旧文档清理（2026-11-04 定：不在 S1）

文档仍在演进、文档站也还没做，集中清理**推迟到想起来 / 真要动它时**，见 `v1.0.0-plan.md` §10.1。
S1 不碰这块。

### T6 外部组件清单

> 状态：已落地（2026-11-07，`infra/components.py` + `tests/test_components.py` + `aris components list`）；
> S1 只做验收，不重写。

**新增** `src/aris/infra/components.py`：PG / pgvector / micromamba / embedding 模型的
来源、版本、校验值集中在这里（`v1.0.0-plan.md` §3.8 已定格式与范围）。

- **形状**：三种 frozen dataclass + 模块级元组，不硬塞一个结构——
  `Archive`（`base_url` + 按平台文件名 + 按平台 sha256）、
  `CondaPackage`（`id` / 精确 `version` / `channel`）、
  `Model`（`repo` / `revision` / `dimension` / `license`）。
- **缺校验就报错**：`require_sha()` 对空串 / 非 64 位十六进制直接抛 `ComponentsError`，
  不允许「跳过校验继续装」。
- **平台键归一**只在这一处：`sys.platform` + `platform.machine()` → `linux-64` / `linux-aarch64`
  （其它平台先明确报「未支持」，不做猜测映射）。
- **收编（同批，不拆开）**：
  - `store/bootstrap.py`：`MAMBA_VERSION` / `MAMBA_URL` / `MAMBA_SHA256` /
    `PG_VERSION` / `PGVECTOR_SPEC` / `CONDA_CHANNEL` 全部删除，改调清单；
    同时修掉 `MAMBA_URL` 的 arch 写死；
  - `store/embedding/local.py`：`DEFAULT_MODEL` / 维度改为从清单 / artifact 取，不定死 384；不再钉 `BEKKO_A25M`；
    加载时传 `revision`（**现在读 `refs/main`，是浮动的**，收编时一并修）；
  - `store/conf.py`：`local_model` 默认值从清单取（**S1 不钉 `BEKKO_A25M.repo`；当前 Bekko，`S5` 改 Granite R2 推荐默认 `inference`；不锁死单一**）。
- **embedding 用 HF revision（commit）锁**，不跟 tag；缓存里只有别的 commit 时**不拿它顶替**
  （否则锁 revision 失效），没有就联网取钉住的那个。
- **用户镜像覆盖（2026-11-07 修订）**：**不新增 `components.toml`**；读现有
  `<data>/config/store.toml` 的 `[mirror]`，只接受 `url`：`"<id>"` = 镜像目录（自动拼官方文件名）、
  `"<id>.<platform>"` = 完整 URL 精确覆盖；`sha256` 永远取清单。镜像必须字节一致。
- **CLI**：`aris components list [--json]`，只读；`doctor` 增一行「清单主版本 vs `<data>/pgdata` 实际」，
  不一致只 warning（重建数据目录不自动做）。
- **不做**：下载逻辑（留在 `store/bootstrap.py`，这里只是事实）；uv（打包工具，归 S13）；
  STT / TTS / 本地推理运行时（v1 不预留空结构）。

### T7 CMCB 缺失语义三态

> 状态：已落地（2026-11-29）。`ServiceMissing` / `set_assembled()` / `service_owner()`、
> `serve.assemble()` 注入装配集、CLI 入口兜底；`tests/test_bus_missing.py`。

`v1.0.0-plan.md` §3.7 已定：`call` 找不到服务时按**归属模块的实际装配状态**分三态，
不再新增 `call_required()`。调用点零改动。

- **`core/bus.py`**：
  - 新增 `ServiceMissing(RuntimeError)`：字段 `service` / `owner` / `suggestions`；
    消息里带归属模块与 `difflib` 模糊建议。
  - 新增 `set_assembled(modules: frozenset[str] | None)`：`serve.assemble()` 注入**本次实际装配**
    的模块名集合；`None` = 没跑过装配（保守退回「miss 一律 `None`」）。
  - 前缀 → 模块反查：由 `infra/modules.py` 的 `MODULES[].services` 生成，不新增第二份表。
  - `call` 的 miss 分支按三态判定（已注册 → 照常；模块没装 → debug + `None`；已装却缺 /
    core 域 / 未知前缀 → 抛）。
- **`serve/__init__.py`**：`state = resolve_modules(load_modules())` 之后**立刻**注入装配集，
  再 import 各模块——保证 `--skip` / `--only` 与 behavior 运行时装配失败都能被正确表达。
- **入口兜底**：`cli` 顶层接 `ServiceMissing` → 打错误 + 非零退出；WebUI 注册异常处理
  → 错误页（不裸 traceback）。
- **测试**：`tests/test_bus_missing.py` 覆盖三态 + 未注入 + 拼错；现有用例若因新语义暴露
  「模块开着却缺服务」的真实装配漏洞，按 bug 修，不放宽断言。
- **不做**：`call_required()` / `has_service` 语义变更 / 读 `modules.toml` 判断装配状态。

### T8 serve 部分启动与 WebUI 端口 fallback（2026-11-22 补）

> 状态：已落地（2026-11-29）。`fatal`/`required`/`optional` 三档、`ok`/`degraded`/
> `failed`/`skipped` 四态、`resident`/`stop`、`needs` 只排序、端口顺延 + `webui.json`；
> `tests/test_serve.py`、`tests/test_serve_t8.py`。

契约在 `docs/forAiDoc/SERVE.md` §3（步骤表）/ §4（端口）/ §5（三档四态、退出码、收尾），这里只记 S1 落地范围：

- **按 `SERVE.md` §5 全量**：`fatal` / `required` / `optional`；步骤结果 `ok` / `degraded` /
  `failed` / `skipped`；`ServeStep` 增 `resident` / `stop`，`needs` 只排序（不再「依赖失败就 skip」）。
  退出码只用 `0` / `1` / `2` / `130`；`required` 失败继续启动、收尾后退出 1。
- **收尾顺序**：`platforms.stop`（10 s）→ `chat.drain`（15 s）→ WebUI 自停 → `store.stop`；
  S1 时后两者可能还没装配，按「存在才调」处理。`run_plan` 包在 `try/finally`，Ctrl-C 同样走收尾。
- **WebUI 端口 fallback**：从 `webui.toml` 的端口向上扫 10 个；bind 成功后**原子写**
  `<data>/state/webui.json`，正常退出删除；崩溃残留由读者按 pid 存活 + `/api/health` 判失效。
- **不取 `instance.lock`**：单实例文件锁放填缝车道（`SERVE.md` §4），S1 只按「没有锁也照常启动」实现，
  等锁落地时再插 `instance` 步骤，不在本批预留开关。

## 4. 不做（明确划线）

- 设置页、元数据写回、`tomlkit`（S8）；
- 配置档目录与迁移（S4）；
- WebUI 外壳 / 样式管线（S2）；
- 插件 / 按 owner 的工具开关（v1.1）；
- 外部组件的下载方式改造（S5）；
- 旧文档集中清理（§10.1，不绑阶段）。

## 5. 已知坑

- **注册靠显式 `register()`**：可关模块的 `__init__.py` 不 `provide()` / 不 import 迁移；
  `load_all()` 只 import `<module>/conf.py`，不能指望 `assemble()`——后者尊重模块开关，
  会把被关模块的配置项漏掉。
- **pydantic 的默认值不能受环境影响**：`Settings()` 会读环境变量，列默认值时要取**类字段默认值**，
  不能 `get_settings()`。
- **`WebUIConfig` 现在是内联类**：不抽出来就没法登记。
- **同一 toml 挂多个类**：`chat.toml`、`search.toml` 各有两个类，键名前缀相同，靠字段名区分；
  测试必须兜住未来撞名。
- **`apply=hot` 不能乱标**：模块在 import 时读配置，没有 `reload()` 的模块一律 `restart`。

## 6. 已确认（2026-11-04）

1. **`tools.toml` 结构**：`[disabled] tools = [...]`，**不写 owner**；整插件开关归插件系统（v1.1）。
2. **工具关掉的效果**：移出模型工具面 + `tools.execute` 拒绝（记 warning）。
3. **模块关闭时的 `config.items`**：仍列出并标注「模块已关闭」，因此走独立的 `load_all()`。
4. **旧文档清理**：不在 S1，改为「想起来再做」（§10.1）。
5. **外部组件清单**（2026-11-06）：`src/aris/infra/components.py`，**Python 常量**（不用 TOML），
   v1 只收 **PG + embedding**，排在 **S1**；用户镜像覆盖细节见 `docs/process/v1.0.0-plan.md` §3.8。
6. **i18n 不做 `--lang`**（2026-11-07）：语言来源 = 进程环境 `ARIS_LANGUAGE` > `settings.toml` 的
   `language` > `auto`；`auto` 按 POSIX 顺序读 `LC_ALL` → `LC_MESSAGES` → `LANG`，`zh` 开头 →
   `zh-CN`，其它（含全未设置）→ `en`。S1 的 en 只覆盖 CLI，WebUI / 配置项文案留 S14。
7. **`doctor` 输出改用 `print`**（2026-11-07）：用户可见结果走 `t()`，日志不翻；模块探针行 S1 不翻。
8. **`load_all()` 清单放顶层**（2026-11-07）：`src/aris/config_registry.py`，`infra` 只留机制；
   AST 测试防新 `conf.py` 漏登记。
9. **mcp 配置项**（2026-11-07）：8 个超时 / 退避字段登记 + `hidden`；表 / 数组字段
   （`store.mirror` / `serve.skip` / `mcp.servers`）不进通用设置页。
10. **S1 执行顺序**（2026-11-07 定，2026-11-29 补全）：T6 验收 → T2 i18n → T1 配置项元数据 → T3 工具开关 → T4 品牌 → T7 CMCB 三态 → T8 serve。
11. **注册改显式（2026-11-07，方案 D）**：可关模块 `__init__` 不 `provide()` / 不 import 迁移，
    收进模块级 `register()`，由 `serve.assemble()` / `cli.main()` 调用；`load_all()` 只 import
    `<module>/conf.py`。`core` 保持 import 即注册。AGENTS §6 / `docs/forAiDoc/CMCB.md` 同步。


---

## CLI 拆分（S1 后填缝，纯搬运单独提交；详细）

**留给 S1，本轮不改 `src/aris/cli.py`。** 已定（`AGENTS` §4/§6 + `todolist` #7 + `docs/forAiDoc/WEBUI.md` + `CMCB` + 本节）。

### 目标与边界

- **独立顶层包 `src/aris/cli/`**，**不放 `src/aris/core/`**，**不做 `modules.toml` 可开关 CMCB 模块**。CLI 是**组装根 / 入口**，**不走总线**（`CLI 组装根` 不走 CMCB）。
- `aris = "aris.cli:main"` **不变**（`cli/__init__.py` 导出 `main`）；`src/aris/cli.py`→`src/aris/cli/`。
- **`arisl` / `arisl-gui` 双名不动**（`AGENTS` §8 + `S13`）；**`aris` 已被 GNU Aris 占用**；`arisl`=`aris`+`project`；**包安装 `arisl` + `arisl-gui`，源码 `aris`**；`arisl` 只是壳→uv→exec `aris`；不另起缩写。
- **不改任何 `_cmd_*` 名 / 参数 / 输出 / 退出码**；`hooks` 不变；`arisl` 逻辑不变。

### 结构

```
src/aris/cli/
  __init__.py      # 只导出 main（兼容 aris = aris.cli:main）
  __main__.py      # 入口转发（python -m aris.cli）
  parser.py        # 顶层 argparse；--version/--help；--version 从 src/aris/__init__.py.__version__ 取（唯一源，不抄第二处）
  main.py          # 只分发；从 commands/* import 并注册；不塞业务
  commands/        # 一个命令域一个文件，各自带 subparser 注册函数
    info.py        # aris info / --version / arisl --version / doctor / services list
    config.py modules.py serve.py db.py store.py llm.py chat.py knowledge.py
    character.py memory.py platforms.py tools.py inference.py autorun.py
    search.py logs.py components.py status.py
```

### subparser 注册 + `--version` / `--help`

- **每个 `commands/<域>.py` 自带 `register(subparsers)`**，`main.py` 只 `import` + 调用 `register`。
- **`parser.py` 顶层** `prog="aris"`（包安装 `arisl` 壳最后 exec `aris`）；`add_argument("--version", action="version", version=__version__)`（从 `aris.__version__`）；`argparse` 原生 `--help`/`-h`；子命令 `-h` 文案保留；`CLI 子命令`落点 `cli/commands/<域>.py` + `cli/parser.py`。
- `--version` 不抄第二处；`aris info`/`doctor`/`services list` 不变。

### 分组（按 `cli.py` 现 1302 行 57 `_cmd_*`，照现有分组，不照抄 archive 11 个）

`info(version/doctor/services)` / `config` / `modules` / `serve` / `db` / `store` / `llm` / `chat` / `knowledge` / `character` / `memory` / `platforms` / `tools` / `inference` / `autorun` / `search` / `logs` / `components` / `status`。**合并要你定，分组基本没问题。**

### 参考优秀做法

- **archive v0.4.4 W3** 原拆法 `parser.py`/`main.py`/`commands/*` + `aris.cli:main` + 纯搬运。
- **OpenCode `packages/cli` 独立于 `packages/core`**；**AstrBot `astrbot/cli` 独立于 `astrbot/core`**；CLI 调底层，不放 core。
- **typer/click/argparse**：本仓库用 **`argparse`**（不引新框架）；`argparse add_subparsers` + `set_defaults(func=...)` + `--version action=version` + `__main__.py`。
- **`arisl`**：单入口壳 exec，**`aris`+`project` 缩写**。
- **`WEBUI「不拆CLI→共享底层」vs CLI 拆分`**：**拆包 vs 复用不冲突**。

### 验收（S1 填缝）

- `bash scripts/check.sh` 全绿（**含 `tests/test_import_boundaries.py`**；`cli` 入口与测试可 import `serve`，`serve` 不 import `cli` 业务…`AGENTS §6`）。
- `aris --help` 不变；`aris services list` 不变；`arisl --version`/`aris --version` 一致 `__version__`；**纯搬运不改行为单独提交**；**不加 test**（这里不为拆 CLI 加新 test；已有 `test_import_boundaries`）。
- `<data>`；`tmp`；不动 `core`；不动 `serve`；`arisl` 不动。
### §4.17 i18n

- **v1 语言范围**：**CLI 做 `zh-CN` + `en` 双语**（帮助 / 提示 / 错误 / `info` / `doctor`）；
  **WebUI 在 v1 只做 `zh-CN`**，配置项 `label` / `desc` 同理；所有用户可见文案仍必须走
  `t()` / 资源，不硬编码，en 资源留到 v1.x 补。**日志消息与 LLM 工具描述不翻**（给模型看的
  文案翻了反而破坏 prompt 稳定性）。
- **资源**：JSON，`src/aris/locales/<locale>/<namespace>.json`，扁平点号 key；命名空间
  `common / nav / settings / errors / cli / config`。WebUI 的 Jinja 全局 `t()`、
  `window.__ARIS_I18N__`（只注当前页命名空间）、`<html lang>` 在 S2 外壳接入。
- **语言选择**：`ARIS_LANGUAGE` > `settings.toml` 的 `language` > `auto`（POSIX 顺序，
  `zh*` → `zh-CN`，其它含全未设置 → `en`）；**不做 `--lang`**，临时覆盖用环境变量。
- **S1 范围**：落 `t()` 基建 + **CLI 全量 en**（帮助 / 提示 / 错误 + `info` / `doctor`）；
  WebUI / 配置项文案 v1 只有 `zh-CN`，但新文案一律走 `t()`，不留到最后回填。
- **插件与文档站**：插件目录自带 `locales/`、SDK 提供 `ctx.t()`（v1.1 随插件系统）；
  文档站 VitePress 自带 locales（v1.1），不阻塞 v1。
- 施工细节（`t()` / 插值 / 命名空间 / 检测顺序 / `doctor` 输出）见
  `docs/process/v1/S1-foundation.md` T2。

### §4.13 工具开关

- **v1 只做按工具开关**；按 owner（整个插件）开关属于插件系统（v1.1），不进 `tools.toml`；
  模块级「整块关」仍由 `modules.toml` 负责。
- **位置**：侧栏「工具」折叠分组下的**工具**管理页（Skills / MCP 各有自己的管理页）；
  配置 `<data>/config/tools.toml` **只记关闭项，缺失 = 全开**。
- **管辖边界**：工具管理页只管**内置 + 插件**工具；**MCP 工具**的启停在 MCP 管理页
  （连同 server 连接状态），不进 `tools.toml`——避免同一事实两处写。
- **默认全开**；**关掉 = 移出模型工具面 + `tools.execute` 直接拒绝（记 warning）**，
  不做「只隐藏、仍可执行」的半开关。模块关闭时其工具自然不出现。
- **来源只读展示**：每行显示提供方（`behavior` / `knowledge` / `mcp` / 插件名），由
  `ToolSpec.owner` 或声明服务名前缀补出，**不写进配置**。
- **生效**：装配时读取，改 `tools.toml` 需重启；S1 不提供热重载。
- 施工细节（种子模板、`aris tools list` 列与 `--json`、未注册名字的处置）见
  `docs/process/v1/S1-foundation.md` T3。

### §3.8 外部组件清单

**一句话**：所有要下载到 `<data>/` 的第三方产物的**来源、版本、校验值**集中写在
`src/aris/infra/components.py` 的 Python 常量里；升级 = 改这个文件 + 发版，不再散落在各模块。
施工细节（三种条目形状、平台归一、收编清单、`aris components list`）见
`docs/process/v1/S1-foundation.md` T6。

- **非配置**：不进 `<data>/config/`、不进设置页、不随配置档；它是「我们测过并承诺支持的那一组版本」，
  属于代码事实，不是可调项。
- **收录范围**：v1 只收**运行期真要获取到 `<data>/`** 的东西——便携 PG、pgvector、micromamba、
  embedding 模型；uv 归 S13，STT / TTS / 本地推理运行时等真正引入时再加，不预留空结构。
- **用户覆盖来源**：**不新增 `components.toml`**；镜像写现有 `store.toml` 的 `[mirror]`，
  **只允许覆盖 `url`**，`sha256` 永远来自 `components.py`。镜像必须是字节一致的副本，否则校验失败。
- **缺校验即失败**：每个可下载条目必须带 `sha256`；缺失或对不上时中止并报错，不允许跳过校验继续装。
- **版本语义**：embedding 模型用 **HF revision（commit）** 锁，不跟 floating tag / `main`；
  PG / pgvector / micromamba 一律精确钉死，不写 `>=`。当前钉 `postgresql=17` / `pgvector=0.8.1` /
  `micromamba=2.9.0-0`（与现有 `<data>/pgdata` 一致）；目标 `18.6 / 0.8.6` 在 S5 连同
  `<data>/pgdata` 重建一起切换。

### §3.6 错误处理

- 必填配置缺失/非法 → 功能不可用 + error 日志；不退出程序。
- CMCB 缺失语义分三态（模块没装 → `None`；已装却缺 / 拼错 → `ServiceMissing`，见 §3.7）；
  调用方只在模块可能没装的地方按「服务不可用」处理，不能直接属性访问。
- 降级必须记日志，禁止静默失败。

### §3.3 配置项与「设置」

- 术语：后端事实叫**配置项**；前端称呼叫**设置**（设置是配置的前端）。
- **设置页覆盖全部配置项**（2026-11-01 定）：正常情况下用户只用前端就能完成所有正常操作，
  CLI 只在出问题、脚本化、故障救援时用。"CLI ≥ WebUI" 指**能力对等（CLI 不少）**，
  不是"要求用户以 CLI 为主"。
- **设置页结构（2026-11-03 定，取消简单 / 高级两个视图）**：顶部「配置档切换 + 按模块分类 + 搜索」，
  下面**只有一套完整列表**——所有配置项按分类分组、组内再分 `section`，某项只在相关开关打开时出现
  （`condition`）。靠分组与条件显隐控长，不做两套视图（两套要额外维护，还容易「简单视图漏项」）。
- **分类呈现（2026-11-01 定）**：顶部一条**横向可滑动的分类 tab 条**（支持左右拖/滑动、
  触屏滑动、滚轮），下面内容区按分类分组，每组一个标题 + 卡片列表；卡片 = 名称 + 一句简述 + 右侧控件。
- **保存方式（2026-11-01 定）**：页面**左下角保存按钮**，只有存在未保存改动时才出现；
  点击 = 写入 TOML + 重载配置。不做逐项即时保存。离开页面时有未保存改动要提示。
- **生效方式（2026-11-01 定）**：能热生效的保存后**自动生效**；需要重启的保存成功后**弹窗提示**，
  给「立即重启 / 稍后重启」两个选项；选稍后的，在**侧栏底部**保留一个持久提醒（无顶栏，靠它兜底）。
  **2026-11-08 收窄**：只有属主模块真的提供 `reload()` 的项才标 `hot`；其余一律 `restart`，
  不承诺普遍热生效。
- **重启实现（2026-11-01 定，参考 AstrBot）**：优雅停机后 **`os.execv` 原地替换进程**
  （同 PID；`sys.executable -m aris <原参数>`；先停插件 / MCP / 调度器、释放 DB 连接池，
  PG 不停——启动是幂等的）。前端点「立即重启」后显示遮罩「正在重启…」并轮询健康接口，恢复后自动刷新；
  超时给「请手动重启」。
  **GUI 不托管后端**：GUI 只是前端（webview 加载 WebUI），后端可独立运行；因此重启始终由后端
  自己完成，不需要 desktop-managed 守卫。
- **原始键名与所在 toml 文件默认不显示**；由前端状态 `show_raw_keys`（`<data>/state/ui.json`，
  默认 `false`）控制，打开后在每条简述下面加一行 `chat.temperature · chat.toml`。
  它在设置页里就是一个**普通卡片**（「界面」分类），但**不是配置项**——不进 `config.items`、不随配置档、
  也不进元数据表；不放页面顶部（顶部已有配置档、分类、搜索，再加会挤）。

#### 高级参数：默认隐藏（2026-11-22 定）

- **只对「调坏了会明显变差」的数值项**：记忆的 `weight.*` / `inject.*` / `extract.*` / `retrieval.*` /
  `card.*` / `notes.*` / `storage.*` / `fortnightly.*`（清单见 §4.7）。普通产品开关
  （如 `inject.people_card`、`fortnightly.enabled`）**常态显示**，不藏。
- 配置项元数据用 **`Item(advanced=True)`** 标记这类项；`hidden=True` 仍表示「永不进通用设置页」，
  两者不混用。S1 只负责让 `config.items` 带出标记，S8 负责开关与显隐。
- **一个开关管一个模块**：记忆 tab 一个「高级记忆参数」，**原「高级检索参数」并入它**——不留两个语义重叠的
  开关。打开时弹一次风险提示（「调错会显著降低记忆质量，恢复默认见本页底部」）。
- 开关状态是前端偏好：存 `<data>/state/ui.json`，**不是配置项**（与 `show_raw_keys` 同类）。
  隐藏只是不渲染，已写入的值照常生效。
- **CLI 不提供写命令**（不新增 `config edit`）：改配置用编辑器 + `aris config show|validate`，
  设置页是正常用户的唯一图形入口。

#### 三个可见性标记（2026-11-26 定）

配置项元数据只保留三个可见性标记，语义不重叠，**不合并**：

| 标记 | 含义 | 渲染规则 |
|---|---|---|
| `hidden` | 永不进通用设置页（如 `mcp` 超时字段） | 优先级最高，任何 tab 都不渲染；CLI 仍可见 |
| `advanced` | 调坏会明显变差的数值项 | 默认不渲染；模块级「高级」开关打开后渲染（见上节） |
| `experimental` | 功能本身未成熟（决策、思考链、版本检测等） | 原 tab 照常可见，并额外归入「实验室」tab（§4.1） |

- `hidden` 优先于另外两个；`advanced` + `experimental` 同时存在时，先受高级开关控制，再进实验室 tab。
- 三个都是 `Item` 的 bool 字段，由 S1 元数据带出、S8 消费；`experimental` 已写入 §4.1 的实验室 tab 约定。

#### 配置项元数据（S1 契约，2026-11-03 定）

- **单一来源**：元数据**贴在 dataclass 字段上**（`Annotated`），默认值就是 dataclass 默认值，
  不在别处再抄一份。
- **机制**（`Item` 字段表、`@config_file`、`iter_items()` / `as_dict()`、`load_all()`、
  `config.items` 返回形状、两条防漂移检查、注册副作用）见
  `docs/process/v1/S1-foundation.md` T1。**不提供 `aris config items` CLI**；全量元数据只经
  `config.items` 总线服务给设置页，CLI 侧保留 `config path/list/show/validate`。
- **写回**：设置页用 **`tomlkit`** 只改对应键，**保留注释与格式**；CLI **不新增写命令**
  （改配置用编辑器，`aris config` 维持只读）。
- **不进通用设置页的**：`providers.toml` / `mcp.toml` / `modules.toml` / `search_engines.toml` /
  `platforms.toml` 这类数组 / 表结构走专用页面（提供商管理、统一连接、MCP 管理、模块开关、搜索顺序、
  消息平台）；通用设置页只覆盖**扁平键值** toml。
- **少数前端状态不是配置项**：主题色、`show_raw_keys`、日志滚动位置等直接读写
  `<data>/state/ui.json`，由设置页的普通卡片承载（与配置项同一套外观），但不进 `config.items`、
  不随配置档。
- 前端**不提供**直接编辑 TOML；要手改时用编辑器（这是出问题时的通道，不是日常路径）。
- **危险 / 结构性操作**（重建向量、切换记忆库后端、迁移数据、恢复备份）不属于"配置项"，
  但前端同样必须有入口（带二次确认与影响说明），不能只藏在 CLI 里。
- 字段语义：
  - 有 `auto` 的字段：留空 = auto（请求中不传该字段，交给服务商决定），默认值以灰字提示；
  - 允许留空的字段：留空合法，不强制 auto；
  - 必填字段留空：保存被阻止，输入框红边 + 红字提示；
  - 直接改配置文件留空：加载时记 error、程序不退出；进入前端弹窗提示，关闭后跳设置页并标红（非编辑态）；
  - 用户执意留空：模块用到该配置时**进入错误处理**（功能不可用 + error 日志），不静默取默认值。
- 「更多配置项」的判定标准：**用户真正会改、且改了不会搞坏内部实现**的才进配置；
  代码枚举、协议细节、内置 UA、接口地址、运行时状态等继续留在代码常量里。

#### 分类 tab：文件 → tab 的映射（2026-11-06 定）

- **一处定义**：`src/aris/infra/config_items.py` 里一张 `CATEGORY_MAP`（文件主名 → tab id + 顺序），
  默认回落文件主名。加新配置文件只改这一行，不在每个字段上重复写 `category`。
- **顺序显式**：按下面的表排，不按字母序、不按发现顺序（参考 Maibot 的 `__ui_order__`、airi 的 `order`）。
- **字段级覆盖** `Item(category=...)`：只给 `settings.toml` 用——它是「启动参数」而不是一个业务模块，
  三个 `llm_*` 归「模型与搜索」，`log_level` 归「日志与通知」，`llm_providers_file` 标 `hidden`。
  其余文件不需要这个机制。

| # | tab | 收哪些文件 | 项数（v1） |
|---|---|---|---|
| 1 | 聊天 | `chat`（将来 + `compact`） | 6 |
| 2 | 模型与搜索 | `settings.llm_*` + `search`（`search_engines.toml` 走专用页，不进这里） | 10 |
| 3 | 决策模型（实验） | `decision`（按聊天的门控不在这里，见 §4.4） | 10 |
| 4 | 记忆 | 将来 `memory` | ~12 |
| 5 | 知识库 | `knowledge` | 11 |
| 6 | 存储与向量 | `store` | 4 |
| 7 | 本地模型 | `inference`（下载源 / 镜像 / pip 索引 / 线程 / 预算 / 卸载 / 重启） | 12 |
| 8 | 服务与网络 | `serve` + `webui` | 8 |
| 9 | 日志与通知 | `settings.log_level` + `logging` + `audit` + `notify` | 6 |
| 10 | 界面 | `settings.language` + `<data>/state/ui.json`（主题、`show_raw_keys`） | 3 |

- 第 9 个同时有**配置项**（`settings.language`，随档）与**前端状态**（主题 / `show_raw_keys`，
  `ui.json`）；后者只借同一个外观，不是配置项（§3.3 上文已定）。2026-11-07 定：`language`
  与主题同页。
- tab 数量的依据：AstrBot 6 个、Maibot ~18 个、airi 12 个卡片入口；Aris 的模块划分比 AstrBot 细、
  比 Maibot 粗，「一屏横向 tab 条不用滑太远」与「模块不被硬塞在一起」的折中。
- **「本地模型」单开一 tab（S5b 定）**：下载源、**模型下载镜像**、**运行时 pip 索引**、CPU 线程、
  显存预算、空闲卸载、worker 重启这些是「这台机器怎么跑本地模型」，与 `store` 的存储参数不是一类；
  塞进「存储与向量」会让 4 项变 16 项，也会误导成「存储设置」。**镜像分两个键**：
  `download_mirror`（模型 CDN）与 `pip_index`（wheel 索引）是两套 CDN，合成一个键会让用户
  以为填一次两边都生效。
- **第 3 个 tab（决策模型，2026-11-11 定）**：决策参数单独成 tab、标「实验」。它和聊天采样、搜索引擎
  都不是一类——塞进「模型与搜索」只有 `model` 一项沾边，塞进「聊天」会把 6 项拉到 16 项。
  tab 条本来就横向可滑动（上面的「分类呈现」），响应式布局下不靠「一屏塞下」省滑动，所以 9 个可以接受；
  开发者口径：**反正要做响应式布局，这种左右滑动的形式是既定的**。
- **不引入第三层分组**：AstrBot 的 AI tab 有 13 个 section 才加「产品组」中间层；Aris 单 tab 最多 5 个 section。
  阈值记一笔：**单 tab 超过 8 个 section** 再考虑加中间层。

#### section 划分（2026-11-06 定）

| 规则 | 内容 |
|---|---|
| 目标 | 单段 **3~12** 项；>12 优先拆，拆不动才留 |
| 小段 | 1~3 项可单独成段，不强行合并（AstrBot 的「管理员」就 1 项） |
| 缺省 | 整个 tab 都没写 `section` → 平铺不显示标题；**部分写、部分没写** → 没写的归末尾「其他」 |
| 作用域 | `section` 是自由字符串，**可跨文件**（`log` 段同时收 `settings.log_level` 与 `logging` 的两项）；文案键 `config.section.<section>` |
| 折叠 | `collapsed` **只给冷门段**（一辈子调不了一次的），不按长度折 |
| 条件 | 字段级 `condition` + 段级 `section_condition`，形状相同 |

| tab | section 划分 |
|---|---|
| 聊天 | 平铺（`compact` 进来后再分 `sampling` / `loop` / `log`） |
| 模型与搜索 | `llm`(3) / `search`(3) / `webopen`(2) / `http`(2) |
| 决策模型（实验） | 平铺（10；`mode` 常显，其余 `condition` 于 `mode != off`） |
| 记忆 | `inject`（四块配额 + `people_card`）/ `weight`（重要阈值、晋升天数与窗口）/ `extract`（触发条件）/ `retrieval`（兜底窗口、随机回忆间隔）/ `card`（人物卡上限）/ `storage`（旧表保留天数，默认 7）/ `owner_label`（归属标记文案，默认「主人」） |
| 知识库 | `chunk`(3) / `search`(2) / `index`(2, `collapsed`) / `upload`(3, `collapsed`) |
| 存储与向量 | 平铺 |
| 服务与网络 | `startup`(5) / `webui`(3) |
| 日志与通知 | `log`(3) / `audit`(2) / `notify`(1) |
| 界面 | 平铺 |

- `llm_providers_file`、`serve.skip` → `hidden=true`：不进页面，CLI / 手改 TOML 仍可用。
  `skip` 是 `--skip` 的持久化补充，属于故障排查，不该占页面。

#### 设置页搜索（2026-11-06 补）

- 搜索**不做「只过滤列表」**：必须能跳过去（参考 airi 的 `?setting=` + 高亮、Maibot 的跨 tab 导航）。
- 结果列表显示「分类 › 小节 › 项名 + 一句简述」，点进去 = 切到对应 tab、滚到该项、短暂高亮。
- 命中项因 `condition` 不满足而当前不渲染 → 结果里标注「当前隐藏」，点击跳到**控制它的那一项**并高亮。
- 搜索匹配 `label` / `desc` / 原始键名（后者仅在用户开了 `show_raw_keys` 时）。

### §3.1 数据目录

- 安装态：**`~/.aris-lyra`**。
  包安装与源码是两种数据位置：**包安装用 `~/.aris-lyra`，源码树用项目根下的 `<data>/`**。
  不上 Flatpak，不做 XDG。
- 解析顺序：`ARIS_DATA_DIR`（进程环境）> 开发树 `./data` > `~/.aris-lyra`。
- 换机 = clone → 拷 `<data>/` → `uv run aris serve`。
- `<data>/` 下必须带：`config/` `pgdata/` `knowledge/` `characters/` `skills/` `autorun/`；
  可重建：`pg/` `bin/` `models/` `logs/` `state/`。

