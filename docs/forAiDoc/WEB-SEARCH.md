# 联网搜索（WEB-SEARCH.md）

> 状态：契约
> 代码入口：`src/aris/behavior/search/`（注册表 `registry.py` + 引擎 `engines.py`）、`src/aris/behavior/tools/web_search.py`
> 事实查看：`aris config show search`、服务清单 `aris services list`（`search.engines.*`）
> 上游契约：`docs/process/v1.0.0-plan.md` §4.5（接进 `S7-llm-connection.md` §4.5）

## 1. 一句话

`web_search` 是**引擎池**而不是单个引擎：`<data>/config/search_engines.toml` 的 `[[engines]]` 顺序即
fallback 顺序，429 冷却、失败换下一个、全失败返回错误 JSON 而不是把异常抛给模型。

## 2. 注册表与顺序（`search_engines.toml`）

- **落点**：`<data>/config/search_engines.toml`，**全局文件**（不随配置档）——它描述「这台机器对外连了谁」。
- **顺序 = 写盘顺序 = fallback 顺序**。
- 条目字段：`id`（`bing` / `tavily` / `exa` / 用户新建 `user-<slug>`）、`kind`、`enabled`，以及按 `kind` 的协议参数。

| `kind` | 协议参数 | 说明 |
|---|---|---|
| `builtin` | — | Bing 直连，**不可删除、可禁用** |
| `api` | `base_url` + `api_key_env` | Tavily 兼容协议；`api_key_env` **只写环境变量名**，密钥仍在 `secrets.toml` |
| `mcp` | `server` + `tool` | 经 MCP；未连接时该条「不可用 + 原因」，**不参与 fallback、不记成搜索失败** |

- `auto` 不落盘：它是页面上的固定首行，语义是**按查询语言分流**（中文 → Tavily、其它 → Bing），
  不可拖动 / 不可删 / 不可禁用。
- 内置 Tavily / Exa **可删除**；用户新建的 `user-*` 可删；新条目追加到末尾。
- `search.toml` 只放扁平键（超时 / 条数 / 截断 / 抓取长度），留在通用设置页；顺序与启停归本文件。

## 3. 失败语义

- **429**：按 `retry-after` 冷却（缺省 60 s）。冷却中的引擎**直接跳过，不算失败**。
- **其它失败**：记 warning 后试下一个，不中断整次搜索。
- **全失败**：返回错误 JSON，不把异常抛给模型层。
- **MCP 来源未连接**：显示「不可用 + 原因」，不参与 fallback，也不计入失败。

## 4. 管理入口

- **WebUI**：`/connections` 的「搜索顺序」分类——顶部输入框写顺序（`bing,tavily,exa`），下方列表可拖动，
  双向实时同步；启停 / 新建 / 删除也在同一页。
- **直接编辑** `search_engines.toml` 也可以。**不为此单开 CLI 子命令**（改配置用编辑器就够）。

## 5. 不做

- 引擎健康度定时自检（频率与成本未定）
- 结果缓存
- 跨会话搜索历史
- 竞速（多引擎同时发、取最快的那个）

## 6. 已知坑

- **Bing 直连三件套缺一不可**：Firefox UA + 先访问首页取 cookie + 查询 URL 带 `form=QBRE`；
  缺任一条会被识别为爬虫或返回低质量结果。真实链接要解 `/ck/a` 的 `u=` 参数（`a1` 前缀 + base64）。
- **查询词必须 URL 编码**（中文不编码直接 400）。
- **摘要要截断**（`snippet_max_len`）：整页正文塞进上下文会挤掉真正有用的部分。

