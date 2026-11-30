# S5b 本地推理（`inference` 模块 · worker · Granite R2）

> 状态：进行中（T1 / T4 已落地）
> 上游契约：`docs/process/v1/S5-local-inference.md`（细节全在那里）
> 代码入口：`src/aris/inference/`、`<data>/runtime/`、`<data>/models/`
> 事实查看：`aris inference status`、`aris modules list`、`aris services list`

## 1. 本批做什么

把 S5 的 T1–T6 + T8 + T9 + T10 落成代码：`inference` 独立模块、worker 隔离、
运行时供给、模型目录、两个后端（chat / embedding）、调度、页面数据接口、决策能力。
**T7（`vllm_omni` + 本地双工）延后 v1.x，不做。**

## 2. 本批补充的三条契约（S5 文档没写死，本批按下面执行）

| 项 | 结论 | 理由 |
|---|---|---|
| `inference.toml` 归属 | **全局**（`<data>/config/inference.toml` 根） | `pgdata` / `models` / `runtime` 都是这台机器的事实；配置档只切「角色怎么说、怎么记」（`infra/profile.py` 的 `GLOBAL_FILES`） |
| `store.embed` / `store.embed_dimension` | **保留为门面**，内部转调 `inference.embed` | `knowledge` / `memory` 的调用点不动；`inference` 关闭时门面抛可读 `EmbeddingError`，不级联 |
| 迁移登记依赖 | `inference` **不 import `store`**，加宽 `test_import_boundaries.py` 的迁移白名单 | 模块声明「已下载模型」，向量表归 `store`；不是业务依赖 |

## 3. 目录结构

```text
src/aris/inference/
├── __init__.py        # 只定义 / re-export；provide() 收在 register()
├── conf.py            # inference.toml（全局档）
├── service.py         # 总线门面：inference.* 的只读事实
├── scheduler.py       # 加载 / 卸载 / 显存预算 / 单实例 / 空闲卸载
├── download.py        # 断点续传 + sha256 + 磁盘检查（T3）
├── catalog/           # 四层：model / artifact / backend / runtime（T3）
├── runtime/           # 后端 venv 供给：安装 / 蓝绿 / 校验 / GPU 闸门（T2）
├── worker/            # 分帧协议 + 受管子进程 + mock worker（T4）
└── backends/          # base 接口 + llama_cpp + onnx_runtime（T5 / T6）

<data>/runtime/            # 可重建（已进 REBUILDABLE_PATHS）
  <backend>/<variant>/<version>/venv/
  current -> <backend>/<variant>/<version>
  run/<worker>.sock        # 0600；目录 0700
<data>/models/             # 模型与 manifest
```

## 4. 任务与状态

| 步 | 内容 | 状态 |
|---|---|---|
| T1 | 模块骨架 + `register()` + 服务前缀 + `paths.runtime_dir()` + `REBUILDABLE_PATHS` | **已完成** |
| T2 | 运行时供给：目录、安装、蓝绿、校验、GPU 探测闸门 | 待开工 |
| T3 | 模型目录 + 下载（四层、sha256、续传、磁盘） | 待开工 |
| T4 | worker 协议 + mock worker + schema 校验器 | **已完成** |
| T5 | `llama_cpp` 后端（chat） | 待开工 |
| T6 | `onnx_runtime` 后端（embedding）+ `store` 侧改走总线 | 待开工 |
| T8 | 调度（状态机、队列、预算、强制加载、空闲卸载） | 待开工 |
| T9 | 页面数据接口（只给数据模型） | 待开工 |
| T10 | `decision` 能力 + 绑定入口 spike | 待开工 |

执行顺序按 T1 → T4 → T2 / T3 → T5 / T6 → T8 → T9 → T10（先定协议再写后端）；T1 / T4 已完成。

## 5. T1 已落地

| 文件 | 改动 |
|---|---|
| `src/aris/inference/__init__.py` | 模块入口；`REQUIRED_SERVICES`；`register()` 只注册 `inference.status` |
| `src/aris/inference/conf.py` | `InferenceConfig` + `get_inference_config()`，扁平键、无预设层 |
| `src/aris/inference/service.py` | `status()`：目录 / CPU / 配置的只读事实，**不创建目录、不下载、不加载** |
| `src/aris/infra/paths.py` | 新增 `runtime_dir()`；`REBUILDABLE_PATHS` 补 `runtime` |
| `src/aris/infra/modules.py` | 登记 `inference`（`services=("inference.",)` / `steps=("inference",)`），叶子模块无 `depends_on` |
| `src/aris/infra/profile.py` | `inference.toml` 进 `GLOBAL_FILES` |
| `src/aris/seed/config/inference.toml` | 新建种子模板 |
| `src/aris/seed/config/modules.toml` | 补 `inference = true` |
| `src/aris/config_registry.py` | `inference.toml` 的配置项进 `config.items` |
| `src/aris/serve/steps.py` | 新增 `inference` 探针（只读；模块关闭时按三态降级） |
| `src/aris/cli.py` | `aris inference status [--json]` |
| `tests/test_inference_module.py` | 新增 7 条 |

## 6. 验收（T1 部分）

- [x] 模块可开关：`aris modules disable inference` 后 `aris services list` 无 `inference.` 前缀
- [x] import 无副作用：顶层不 `provide()`、不登记迁移、不碰文件系统
- [x] `inference.status` 只读：不创建 `runtime/` 与 `models/`，返回值可直接 JSON 序列化
- [x] `aris inference status` 实跑通过（本机 24 核 / 8 线程，运行时未安装）
- [x] `bash scripts/check.sh` 全绿（524 passed, 10 skipped）

## 7. 已知坑

- **`aris modules disable` 改的是当前配置档的 `modules.toml`**（S4 起随档），调试时注意 `ARIS_DATA_DIR`。
- **`uv run` 在本机必须带 `UV_CACHE_DIR=$PWD/data/.uv-cache`**，否则 `~/.cache` 只读会直接失败。
- **`register()` 必须幂等**：CLI 入口与 `serve.assemble()` 都会调它。

## 8. 后续（本批其余任务）

见 §4 表格；每个任务落地时补进本文件，不另开文档。

## 9. T4 已落地

| 文件 | 内容 |
|---|---|
| `worker/proto.py` | `[type: u8][len: u32 BE][payload]`；`read_exact`；16 MiB 上限在**读负载前**拒绝；`proto.*` 错误码 |
| `worker/schema.py` | 纯 Python schema 校验器 + 19 条消息族；`bool` 不当 `int`；major 协商；错误码命名空间校验 |
| `worker/mock.py` | 纯 Python mock worker（进程内 + Unix socket 两种用法），出站也过 schema |
| `worker/client.py` | 握手（`client.hello` → `ready`）、req_id 自动生成、流式 `stream()`、ping 看门狗 5s×3 |
| `tests/test_inference_worker.py` | 新增 31 条：分帧 / 短读 / 超限 / schema / mock / 真 socket 端到端 / 并发配对 |

**协议层定下来的两条**（施工中发现、已写进代码注释）：

1. **worker→主进程的 `hello` 与主进程→worker 的握手不是同一条消息**：前者带 `backend` /
   `backend_version` / `python`，后者只带 `protocol`。共用一个名字会让「同一套校验器双跑」
   失去意义，故主进程侧用 `client.hello`。
2. **带 `req_id` 的请求，应答必须回同一个 `req_id`**：客户端未显式给就自动生成。
   漏了它并发 ping 会串台（实测 4 并发丢 1–2 条），这是协议约定不是实现细节。
