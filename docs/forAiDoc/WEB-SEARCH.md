# 联网搜索方案留档（WEB-SEARCH.md）

> 本文件记录项目联网搜索方案的完整演进历史，包括**已删除**的 Playwright
> 浏览器链路（勿再实现）与当前主链路 Bing 直连 + Tavily 兜底。`AGENTS.md` §4 与
> §11 为权威结论，本文档补充实现细节与恢复要点。

## 当前方案（2026-08-14 起：Bing 直连为主 + Tavily 兜底）

**`src/aris/behavior/tools/web_search.py`**，多引擎编排：

- **Bing 直连（默认主链路）**：HTTP 直连 `www.bing.com` 搜索页，无 API key、零成本。
  - 关键实现细节（2026-08-14 实测，**缺一不可**）：
    - **Firefox UA**（Chrome UA 需 sec-ch-ua 系列头配套指纹，否则被识别为爬虫）
    - **先访问首页拿 cookie**（`MUID` 等会话），再搜索。不带 cookie 时 Bing 偶发
      返回官网首页等低质量结果（实测 `python 3.14 新特性` → `Welcome to Python.org`）
    - 搜索 URL 带 **`form=QBRE`** 参数（真实浏览器搜索请求均带）
    - 查询词必须 `urllib.parse.quote` URL 编码（中文不编码直接 400）
  - 链接解码：结果 href 是 `/ck/a` 重定向包装，取 `u=` 参数（`a1` 前缀 + base64
    真实 URL）解码拿真实链接；解码失败保留原链接（web_open 跟随重定向兜底）。
  - 解析：BeautifulSoup 定位 `li.b_algo`，标题 `h2 a`、摘要 `p`。
  - 稳定性实测：带 cookie 会话后 6/6 稳定返回高质量结果（知乎/腾讯云 + python 文档）。
- **Tavily 兜底**：`TAVILY_API_KEY` 走 `.env`，Bing 失败（限流/断连/无结果）时自动降级。
- **引擎顺序**：`<data>/config/search.toml` 的 `prefer_engine`（默认 `"bing"`；可切
  `"tavily"`，或 `"auto"` 按查询语言分流——含中文走 Tavily）。Bing 失败时
  自动降级 Tavily，成功引擎如实写入返回 JSON 的 `engine` 字段。
- **摘要清洗**：`_clean_snippet` 对摘要做 HTML 实体解码 + 折叠空白 + 取最长文本块，
  过滤 Tavily content 里的页面导航噪音（实测博客园 `logo/搜索/写随笔` 等）。

**网页正文读取**（`web_open(id: int)`，同文件，未变）：

- 按 id 从 `_recent_results` 取 url → `httpx` GET（浏览器 UA + 超时 + 跟随重定向）
  → `trafilatura` 提取正文纯文本（过滤导航/页脚/广告）→ markdown 返回。
- 返回格式：

  ```json
  {"type": "web_open_result", "id": 2, "content": "# 标题\n\n原文链接：...\n\n正文…"}
  ```

- 失败降级：id 不在最近结果 / 抓取失败 / 正文提取为空（动态渲染页面）→
  `{"type": "web_open_error", "id": ..., "error": "..."}`（如知乎等反爬站）。
- 正文长度截断（默认 4000 字符）与抓取超时（默认 20s）在 `<data>/config/search.toml`
  （`webopen_timeout_seconds`、`webopen_max_chars`）。
- 注意：`web_open` 只能点开**最近一次** `web_search` 的结果，搜索新关键词后
  旧 id 失效（覆盖式缓存）。agent 可自主多轮换搜索词（试错）。
- 局限：不适用于 JS 动态渲染页面（正文提取为空）；国内源未做深抓。

## 第三程重整（2026-10-25：引擎池结构化）

> 详见下文「第三程重整（2026-10-25：引擎池结构化）」一节
>（引擎池的长期契约以该节与 `behavior/search/` 代码 docstring 为准）。

结构变化：引擎从 `tools/web_search.py` 拆到子包 `behavior/search/`：
- `search/base.py`——归一化 `Result`（url/title/content/published，抄 opencode
  形状去掉多 KV/会话亲和）、`EngineFailure`（自带 provider 元数据 + 可选
  retry-after）、`SearchAllFailed`、冷却表与尝试循环（`attempt_search`）；
- `search/engines.py`——三个引擎实现（`bing_search` / `tavily_search` /
  `exa_search`），契约：`(query, count, timeout) -> list[Result]`；
- `search/render.py`——统一渲染 markdown + `RECENT_RESULTS` 收档
  （id→url，web_open 点开依据）；无链接的条目不收档（点不开）。

新增能力：
- **Tavily keyless 模式**：无 `TAVILY_API_KEY` 时改发
  `X-Tavily-Access-Mode: keyless` 头走免费通道；有 key 行为不变。
- **Exa 引擎**：经第二程 `mcp` 模块接 `mcp.exa.ai`（免 key），server 名固定
  `exa`（`<data>/config/mcp.toml` 的 `[servers.exa]`），工具 `web_search_exa`，
  markdown 回包正则解析成 Result；server 未配置/未连接时引擎缺席。
- **429 冷却**：HTTP 429 时解析 `retry-after`（秒数或 HTTP 日期），
  冷却中的引擎跳过（缺席原因给模型可见，`prior_failures` / `failed` 字段）；
  无该头的引擎按 60s 缺省冷却。冷却进程内即可，无跨会话状态设施。
- **结果 JSON 增量字段**：`failed`: `[{provider, error}, ...]`（本轮试过但
  折了的引擎，成功与全失败两种 JSON 都带）——模型与 WebUI 都知道谁出的错。
- `prefer_engine` 合法值扩为 `bing` / `tavily` / `exa` / `auto`。

**不变动的**：`web_open` 还是 id → 抓正文的老约定；工具名 / schema /
`web_search_results` / `web_search_error` / `web_open_result` /
`web_open_error` 外层标识全部保持（模型侧零感知）；http_request 工具不受影响。

### 后续方向（v1.x，勿现在实现）

- 国内源深抓（正文提取 + 反爬处理）；**v1.0 不做**。
