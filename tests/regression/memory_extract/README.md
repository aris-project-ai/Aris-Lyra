# 记忆抽取回归样例

用真实模型检查事件抽取的粒度有没有漂移。**默认不进 CI、默认不收集**；
`MEMORY.md` §11 定的口径，换模型或改抽取提示词时手动跑一次。

## 怎么跑

```bash
# 需要 PG 已经在跑（lite 库也要借 store.connect）
uv run aris db start

# 用本地小模型（默认 Ollama MiniCPM5）
ARIS_MEMORY_REGRESSION=1 uv run pytest tests/regression/memory_extract -q -m memory_regression

# 或换成开发者提供的云模型
ARIS_MEMORY_REGRESSION=1 ARIS_LIVE_MODEL=deepseek/deepseek-flash \
  uv run pytest tests/regression/memory_extract -q -m memory_regression
```

模型引用来自 `tests/support/live.py`（`ARIS_LIVE_MODEL`，缺省 `ollama/openbmb/minicpm5-2b:latest`）。
云模型的 key 仍放 `<data>/config/secrets.toml`。

## 样例格式（`cases.jsonl`，一行一条）

```json
{"id": "extract-001",
 "dialogue": [{"role": "user", "content": "…", "at": "2026-12-01T20:00:00+08:00"}],
 "expect": {"min_events": 1, "max_events": 4,
            "must_include": ["吉他"], "must_not_include": []}}
```

- `dialogue`：`role` / `content` / `at`（ISO8601，可省）；
- `expect.min_events` / `max_events`：事件条数范围；
- `expect.must_include`：事件正文或 brief 里必须出现的要点；
- `expect.must_not_include`：反例，出现了就算失败（纯寒暄应当 0 条）。

只做确定性断言，不做 LLM 评分，也不验收「像不像」。样例要从真实失败里长出来，
不要为了跑绿而放宽。
