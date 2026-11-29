# 依赖版本管理策略

> 状态：契约
> 适用范围：主进程依赖（`pyproject.toml` + `uv.lock`）与本地推理 worker 依赖
> 事实查看：`uv tree`、`uv lock --dry-run`、worker 的 `runtime.json`

## 1. 为什么要分层

两类依赖的**演进速度差一个数量级**：

| 类别 | 例子 | 发布节奏 | 锁死的代价 |
|---|---|---|---|
| 主进程基础依赖 | fastapi / httpx / pydantic / psycopg | 季度级 | 小（稳定，锁了不亏） |
| AI 推理依赖 | openvino / onnxruntime / llama-cpp-python / torch | **每天** | 大（新硬件支持、bug 修复都吃不到） |

用一个 `uv.lock` 同时管两类，只能二选一：锁死则 AI 层永远落后，放开则主进程随时可能被坏版本拖垮。
所以**分两类分别管**——这也是 S5b 把推理移出主进程之后天然成立的边界。

## 2. 主进程依赖（锁死）

- `uv.lock` 全量锁定，**不做定时自动升级**。
- 升级时机：CI 失败、安全公告、或需要新语言特性时，用 `uv lock --upgrade` 一次性升。
- `requires-python = ">=3.15"`；升级 Python 版本时同步改 CI 与 `.python-version`。
- **重依赖不进主进程**：`onnxruntime` / `openvino` / `torch` / `sentence-transformers` 一律不在
  `[project.dependencies]` 里；需要它们的地方走 worker（见 §3）。
  `embedding-legacy` 组只为「Python 3.14 及以下临时跑主进程推理」保留，默认不装，**不再往里加功能**。

## 3. AI 推理依赖（worker，不锁精确版本）

- 每个后端一个独立 venv：`<data>/runtime/<backend>/<variant>/<version>/venv`（见 `S5-local-inference.md` §3）。
- **安装时取最新兼容版**，只约束**主版本范围**：

  ```toml
  onnxruntime      = ">=1.32,<2"
  openvino         = ">=2026.4,<2027"
  llama-cpp-python = ">=0.3.37,<0.4"
  ```

- 装完写 `runtime.json`：`backend / variant / python / packages（含实际版本） / aris_version / installed_at`。
- **启动时探测实际版本**并与预期比对，不一致只记 warning 并展示实际值，不拒绝启动。
- 升级走**蓝绿**：新版本装进新目录 → 校验 → 原子切 `current` → 保留旧目录一轮（`S5-local-inference.md` §3「更新与卸载」）。

## 4. 自动化更新（CI，不阻塞主线）

- 定时 job（每周）跑一次「AI 依赖最新版能否安装」：在 worker 的临时 venv 里按 §3 的范围装一遍。
- 失败只通知，**不失败主线**——AI 依赖有破坏性变更时我们按需处理，而不是被 CI 卡住。
- 主进程依赖的升级 PR 低频（季度 / 按需），AI 依赖的升级由 worker 自身承担，不进主进程 lock。

## 5. 与 Python 版本的关系

- 主进程升 Python 时，**先查每个直接依赖是否已有对应 cpNNN wheel**；没有就升级该依赖版本
  （通常是新版本补齐了 wheel），**不在用户机器上编译**。
- 事实上 S5b 之前的一次升级踩过坑：`pydantic-core 2.46` / `jiter 0.16` 在 3.15 上无 wheel，
  但升到 2.50 / 0.19 后都有；结论是**先查最新版，再决定是否编译**，而不是直接退版本。
- worker 统一 Python **3.13**：`llama-cpp-python` 的 GPU wheel 是 `py3-none`、
  `onnxruntime` 有 cp313 wheel、`vllm-omni` 要求 `<3.14`，一套版本覆盖全部后端。

## 6. 一句话

**稳定层锁死、AI 层跟新、worker 隔离、CI 只通知不卡线。**
