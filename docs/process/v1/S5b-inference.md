# S5b 本地推理（`inference` 模块 · worker · Granite R2）

> 状态：已完成（T1–T6 / T8 / T9 / T10；T7 双工延后 v1.x）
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
| T2 | 运行时供给：目录、安装、蓝绿、校验、GPU 探测闸门 | **已完成（真装验证）** |
| T3 | 模型目录 + 下载（四层、sha256、续传、磁盘） | **已完成** |
| T4 | worker 协议 + mock worker + schema 校验器 | **已完成** |
| T5 | `llama_cpp` 后端（chat） | **已完成（真机验证）** |
| T6 | `onnx_runtime` 后端（embedding）+ `store` 侧改走总线 | **已完成（真机验证）** |
| T8 | 调度（状态机、队列、预算、强制加载、空闲卸载） | 待开工 |
| T9 | 页面数据接口（只给数据模型） | **已完成** |
| T10 | `decision` 能力 + 绑定入口 spike | **已完成** |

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

## 10. T2 已落地

| 文件 | 内容 |
|---|---|
| `runtime/layout.py` | `<runtime>/<backend>/<variant>/<version>/venv` + `runtime.json` + `current` 符号链接（`os.replace` 原子切换） |
| `runtime/detect.py` | `nvidia-smi` / `rocm-smi` / Vulkan 探测 + sysfs 显存；磁盘按「体积 × 2」检查 |
| `runtime/install.py` | `uv venv --python 3.13` + `uv pip install`；蓝绿、幂等、失败留旧版本 |
| `backends/` | `base.py`（后端协议、能力、格式）+ `install_spec.py`（v1 只有 `llama_cpp` / `onnx_runtime`） |
| 总线服务 | `inference.hardware` / `inference.runtime.list` / `.install` / `.remove` |
| CLI | `aris inference hardware` / `runtime list|install|remove` |
| `tests/test_inference_runtime.py` | 新增 19 条（17 常规 + 2 真装，真装需 `ARIS_INFERENCE_INSTALL=1`） |

**与 S5 §3 目录示意的一处细化**：文档只画了一个 `current`；多后端并存时一个指针不够，
故 `current` 落在 `<backend>/<variant>/` 下（每个后端 × 变体各一个），语义不变。

**GPU 探测不落盘**（S5 §3 明文要求）：换卡 / 换驱动后立刻生效，不会留过期事实。
`inference.hardware` 每次现探，`inference.status` 不探（避免每次状态查询 fork 子进程）。

## 11. 镜像源（S5b 实测补充）

**问题**：本机直连 PyPI **55.5 s/请求**，`uv pip install onnxruntime` 挂十几分钟不动。

| 源 | 响应 |
|---|---|
| `pypi.org` | 55.5 s |
| 清华 TUNA | 0.50 s |
| 阿里云 | 0.14 s |
| **USTC** | **0.43 s** |

**做法**：镜像不做硬编码，进 `inference.toml`（**两个独立键**）：

```toml
# 模型 CDN（ModelScope / HuggingFace 之外的镜像）
download_mirror = ""

# wheel 索引（装运行时用）
pip_index = "https://mirrors.ustc.edu.cn/pypi/simple"
```

- 两者**分开**：模型与 wheel 是两套 CDN，合成一个键会让人以为填一次两边都生效；
- 留空 = 官方源，不改变默认行为；
- **glibc / 架构约束不变**：镜像只换下载地址，版本约束与校验全部照旧（`DEPENDENCIES.md`）。

**设置页**：新增「本地模型」tab（第 7 个），`inference` 的 12 项全部进 `config.items`。
镜像与索引都在这里改，不必开文件。

**实测**：配 USTC 后 `aris inference runtime install onnx_runtime --variant cpu` **2 分 45 秒**装完
（onnxruntime 1.32.0 / tokenizers 0.23.3 / numpy 2.5.5，165 MB）。

## 12. 多模型并发（本批口径）

S5 文档 §7 写「同一模型单实例」，本批把「不同模型」这一层补明：

| 层 | 规则 |
|---|---|
| **同一模型**（同一 artifact） | **单实例**：多角色 / 多会话复用同一 worker，不按会话复制 |
| **不同模型** | **各自一个 worker，可同时在场**（embedding 常驻 + chat + decision 互不挤占） |
| **显存** | 按「所有已加载占用之和 ≤ 预算」判定；不足时**拒绝并列出可卸载项**，不自动驱逐 |
| **空闲卸载** | 每个模型独立计时（各自的 `last_used`），互不影响 |

- worker 名字必须带模型标识（`<backend>-<model>-<pid>`），否则多模型会抢同一个 socket；
- 强制加载仍是**每次确认、不记忆**（S5 §7），与并发无关；
- 混用模型算向量是禁止的（`MEMORY.md` §12.1「同维度不同模型也不可互换」），
  并发只解决「同时在跑」，不解决「向量可互换」。

## 13. T6 真机验证通过（本机实测）

> 环境：24 核 CPU / 无 GPU / onnxruntime 1.32.0 CPU EP / fp32 / 24 核线程上限 8。
> 模型：`granite-embedding-97m-multilingual-r2` ONNX fp32（397 MB，4 个文件）。

**吞吐与延迟**

| 指标 | 实测值 |
|---|---|
| 冷启动加载 | **2.4 s**（OS 页缓存命中时）/ 21.6 s（首次读盘） |
| worker 常驻内存 | **654 MB** |
| 单条延迟 P50 | **14.8 ms** |
| 单条延迟 P95 | 15.7 ms |
| 批量吞吐（16 条 / 批） | **139 条/秒** |
| 批量吞吐（64 条 / 批） | 138 条/秒 |
| 长文本（9500 字 → 截断 2048 token） | 2.3 s，内存 1.1 GB |

**语义质量**（余弦相似度）

| 对照 | 相似度 |
|---|---|
| 同义（"今天天气怎么样" / "今天气候如何"） | **0.907** |
| 无关（天气 / 机器学习） | 0.722 |
| 中英跨语言（机器学习 / transformer architecture） | 0.796 |

语义区分度成立（同义 − 无关 ≈ **0.19**），384 维向量空间可用，中英跨语言能力正常。

**估算**：一条 500 字的知识库块约 350 token，吞吐 139 条/秒 → **一万块文档约 72 秒**摄入（不含分块与入库）。

**验证中发现并修掉的两个真缺陷**（都会在无人值守时静默失败）：

1. **worker venv 缺 `msgpack`**：协议层依赖漏进后端依赖清单，worker 在握手前就 `ModuleNotFoundError`。
   已补进 `install_spec` 的两个后端（协议依赖不是后端自己的需要，但每个后端都得带）。
2. **能力表校验时机错**：`ready` 在模型加载**之前**发出，此时 `capabilities` 必然是空的；
   真正的能力在 `loaded.capabilities` 里。已改成握手只验存活、加载后再验能力。

## 14. 推荐模型的元信息与自动配置

**元信息写进 artifact，不写进用户配置**（`embedding.json` 挂在 artifact 目录下）：

| 字段 | 来源 | 能否探测 |
|---|---|---|
| `dimension` | ONNX 输出形状 | ✅ 加载时；推荐清单预填作兜底 |
| `pooling` | artifact 声明 | ❌ **推不出来**，必须声明 |
| `query_prefix` / `document_prefix` | artifact 声明 | ❌ **推不出来**，必须声明 |
| `normalize` | artifact 声明 | ❌ 习惯约定，必须声明 |
| `max_length` | `config.json` 的 `max_position_embeddings` | ✅ |

- **推荐模型**：清单里写全 → 下载时自动落盘，用户只选模型名（`aris inference models add <id>`）；
- **自定义模型**：没有清单可依，pooling / 前缀 / 归一化**要求用户填**——不猜默认值，
  猜错是静默变差（向量照样能存能查，只是没有意义）；
- 首次添加推荐模型时自动写 `default_embedding_model`（仅当该键为空，不覆盖用户选择）。

**库绑定模型身份**（`MEMORY.md` §12.1，知识库复用同一套）：

- 新表 `knowledge_embedding_identity`（单行）记录 `provider + model + revision + dim`；
- 块表补四列 `embedding_*`，便于「换模型后筛出旧模型的块」；
- `ensure_schema()` 改为**身份校验**：同维度不同模型也报错，不静默混用；
- 类型 `ModelIdentity` 归 `infra`（跨模块共享的纯数据），`knowledge` 不必 import `inference`。

### 长文本内存：一个必须分开的概念

**`native_context`（模型原生上下文）≠ `max_length`（推理上限）**。实测数据：

| 输入 token | 耗时 | worker RSS |
|---|---|---|
| 200 | 0.07 s | 659 MB |
| 1000 | 0.60 s | 755 MB |
| 2000 | 2.09 s | 1140 MB |
| 4000 | 7.41 s | **2730 MB** |
| 8000 | 直接爆（>4 GB） | — |

**根因**：Transformer 自注意力是 O(n²)。Granite R2 的 32K 是**训练上限**，不是 CPU 上
能跑的推理上限——按 32K 截断会让一次 embed 吃掉几个 GB，且耗时从毫秒级涨到分钟级。

**结论**（已写进代码）：

- `max_length` = **推理上限**，推荐清单取 **2048**（够覆盖知识库块与记忆条目）；
- `native_context` = 模型原生上下文，**只作展示与「还能不能调高」的依据**，不用于截断；
- 需要处理超长文本时，由**调用方先分块**（知识库本来就在分块，块上限 800 字符），
  而不是把整篇丢给 embedding 模型。

修正后：9500 字输入 **2.3 s / 1.1 GB**（截断到 2048 token），不再爆内存。

> 这一条是**实测发现的**，S5 文档原文只写「32K 上下文」，没区分训练上限与推理上限。

## 15. 多后端与变体（调研结论）

### 术语：后端 vs 变体

- **推理后端** = 执行框架：`llama_cpp` / `onnx_runtime`（`vllm_omni` 随双工延后 v1.x）；
- **变体** = 同一框架按硬件区分的产物，**在安装期决定**。

### 调研事实（2026-12-01 实测 + PyPI 元数据）

| 变体 | 包 | 内含 EP | Linux cp313 wheel |
|---|---|---|---|
| `onnx_runtime/cpu` | `onnxruntime` | CPU | 有 |
| `onnx_runtime/cuda` | `onnxruntime-gpu` | CUDA + CPU | 有 |
| `onnx_runtime/openvino` | `onnxruntime-openvino` | OpenVINO + CPU | 有（1.24.1，落后一个 minor）|
| `onnx_runtime/directml` | `onnxruntime-directml` | DirectML + CPU | **无，只有 Windows** |

| 变体 | 索引 | 说明 |
|---|---|---|
| `llama_cpp/cpu` | PyPI | — |
| `llama_cpp/cu124` / `rocm72` / `vulkan` | 各自独立的 wheel 索引 | wheel 是 `py3-none`，不绑 Python |

**关键发现**：`ort.get_all_providers()` 认得 **19 个 EP 名**，但**本机实际可用只有**
`AzureExecutionProvider` 与 `CPUExecutionProvider`——**能识别不等于可用**，必须按
`get_available_providers()` 选。这就是「变体必须在安装期定」的硬理由。

### 设备选择

`inference.toml` 新增 `device`（`auto` / `cpu` / `cuda` / `openvino` / `directml`）：

- `auto`：按 `CUDA → OpenVINO → CPU` 取第一个**实际可用**的 EP；
- 显式指定但变体里没有该 EP：报 `device.not_available`，提示装哪个变体；
- **换变体不重写向量**：向量由模型权重决定，与执行设备无关（已写进 `MEMORY.md` §12.1）。

### `MEMORY.md` §12.2 的修正

原文列了 `auto | openvino | onnx-cpu | onnx-cuda | onnx-directml | torch | llama.cpp`，
把「后端」和「设备」混在一起。已改为「后端 × 变体」两层，并说明：

- `openvino` 是 ONNX 的**变体**（提供 EP），不是独立后端；
- `directml` 只有 Windows wheel，Linux 装不到；
- **不设 `torch` 后端**：v1 本地推理只有 ONNX 与 llama.cpp 两条路径，`torch` 留给将来的插件体系。

### 新增查询入口

`aris inference backends`：列出所有后端 × 变体的包 / 设备 / 体积 / 可装性。
本机输出示例（无 GPU）：

```text
- llama_cpp/cpu           cpu        200 MB (默认)  可装
- llama_cpp/cu124         cuda      1000 MB         不可装（未检测到 CUDA 设备）
- onnx_runtime/cpu        cpu        200 MB (默认)  可装
- onnx_runtime/openvino   openvino   400 MB         可装（无 Intel GPU 时退回 CPU）
- onnx_runtime/directml   directml   300 MB         不可装（只有 Windows wheel）
```

## 16. 「同维度不同模型」到底能不能比（调研 + 本机实测）

### 结论

**不能。** 而且失败方式是**静默的**——不报错、维度对得上、距离照算，只是结果是噪声。

### 证据（3 方面）

**1. 理论**：embedding 是「文本 → 固定维度空间中的点」的**学习函数**。维度是公开的，
但**每个轴的含义不是**——它们是一次训练运行的产物（数据、目标函数、初始化、随机种子）。
所以「维度 347 在一模型里编码的东西」在另一模型里毫无关系，不存在通用嵌入空间。

**2. 实证（跨模型）**：一项对 MiniLM-L6 / BGE-large / Nomic-embed / GTE-large 的研究发现，
四个模型对同一批句对的**排序相关很高**（Pearson r = 0.973），但**分数尺度差异极大**：
平均余弦从 **0.739（MiniLM）到 0.915（GTE）**，相似度地板从 **-0.071 到 0.665**。
在 0.5 这类二分类阈值上，某些类别的模型间一致率**低至 20%**。

**3. 本机实测（Granite 97M，384 维）**：

| 对照 | 余弦 |
|---|---|
| 语义**无关**语句两两（45 对） | 最小 0.629 / **中位 0.684** / 最大 0.767 |
| 无关语句 95 分位（即「地板」） | **0.731** |
| 同义对 | 0.907 / 0.936 / 0.921 |
| 对照：随机高斯 384 维向量 | 均值 **0.003**（各向同性参照） |

**这张表说明两件事**：

- **模型空间的各向异性极强**：无关文本的余弦是 **0.68**，不是 0；随机向量才是 0。
- **同维度不同模型绝对不可混**：换一个模型，那 0.68 的地板会变成别的数（研究里是
  -0.071 到 0.665 之间），旧向量与新查询的相似度完全落在噪声区。

### 由此改掉的两处设计

**① `EmbeddingMeta` 新增 `similarity_floor`**（模型固有事实，写进 `embedding.json`）：

- 调用方判「相关」必须用**相对阈值**（高于地板多少），不能用绝对阈值 0.5/0.7；
- 用 0.7 当阈值在本模型上会把**几乎所有文本判成相关**（地板就 0.73）；
- 这条直接约束 `memory` 的消歧（`MEMORY.md` 里写的「向量阈值 0.85」）与知识库检索阈值。

**② 阈值必须按模型校准，不能抄全局常数**：不同模型的分数尺度差 0.18 以上，
「0.85 算相关」在 MiniLM 上是强匹配、在 GTE 上可能只是中等——所以地板跟着 artifact 走。

### 对 `MEMORY.md` 的连带影响（待确认）

`MEMORY.md` §5.3 写「字符串 + 向量阈值 0.85」做实体消歧。按本机实测，Granite 的地板是 0.73，
0.85 只比地板高 0.12——**可能偏松也可能偏紧，取决于文本分布**，需要实测确认。
这条我先不改 `MEMORY.md`，等你定：是在记忆批次实测校准，还是现在就定一个相对阈值口径。

## 17. T5 真机验证通过（本机实测）

> 环境：24 核 CPU / 无 GPU / llama-cpp-python 0.3.38（官方 wheel，经镜像取回）
> 模型：`Qwen2.5-0.5B-Instruct` Q4_K_M GGUF（469 MB，仅作验证用）

| 项 | 实测 |
|---|---|
| 加载（冷，含读盘） | 11.5 s |
| 加载（热，页缓存命中） | **3.7 s** |
| 首 token 延迟 | **0.86 s** |
| 60 token 生成总耗时 | 1.44 s |
| 流式分片 | 23 段 `chat.delta` |
| **取消生效延迟** | **~20 ms**（0.71 s 发起 → 0.73 s 结束） |
| 中文输出 | 正确 |

**能力探测**（加载后校正，不按文件名猜）：

```json
{"chat": true, "tools": true, "stream": true, "n_ctx": 2048,
 "chat_format": "chat_template.default"}
```

`tools: true` 来自 **GGUF 内嵌的 chat template** 里确实有工具分支，不是猜的。

### 实现上必须注意的一点：chat 必须在线程里跑

worker 的读循环是**单线程**。如果 `chat.start` 在循环里同步生成，`chat.cancel` 永远读不到——
取消功能等于不存在。所以生成在后台线程，主循环继续读消息。

**连带发现**：`chat.cancel` **不能等回复**。worker 收到取消后不会立刻回包，真正的
`chat.end(cancelled)` 由生成线程在下一个 token 边界发出；如果调用方在这里等回复，
取消反而变成阻塞（首次实测就卡了 300 s）。故提供 fire-and-forget 的
`WorkerClient.cancel(req_id)`。

## 18. T9 页面数据接口

只给**数据模型**，页面布局由开发者设计（S5 §11）。`inference.page.overview` 一次给全量，
避免前端拼五次请求。

```json
{
  "models": [卡片],        // 清单 × 下载状态 × 内存状态
  "runtimes": [三层],      // backend / variant / version + current + broken
  "runtime_root": "…",
  "recommended": [推荐],   // 目前只有 embedding
  "hardware": {"gpu": {...}, "disk_free_mb": N},
  "scheduler": {"budget_mb", "used_mb", "queue_max", "idle_unload_min", "models": [...]}
}
```

每张卡片：`id / name / kind / capabilities / license / verified / notes / state /
artifacts[] / current_artifact / backend / vram_mb / forced / idle_s`。

**状态取值**（S5 §11「状态行要能区分」6 种）：`not_downloaded` / `downloaded` / `ready` /
`busy` / `loading` / `unloading` / `failed`。

**容错**：调度器没起来时页面照样出数据（`scheduler.models` 为空），不让一个组件的问题
变成整页 500（与 `AGENTS` §4.1 那条教训一致）。

## 19. T10 决策能力（托管链路，**不预置模型**）

范围按 `S5` §9 与 `plan` §4.12：**只做能力与托管链路**，门控与 `decision.toml` 仍归 S11。

### 绑定入口 spike 结论（2026-12-02 实测）

| 候选 | 结论 |
|---|---|
| `llama-cpp-python` 0.3.38 | **没有** decision 入口：包内 grep 无 `systemone` / `decision`，`dir(Llama)` 也无对应方法 → 不能当绑定层 |
| **`xllamacpp` 0.2.7** | **有** `server.handle_systemone(request)`；README 的 Decision Models 一节给出完整用法，要求 decision GGUF + 含 llama.cpp b11361 以上的构建 → **选它** |

PyPI 事实：`xllamacpp` 0.2.7 有 `cp313-manylinux_2_17_x86_64` wheel（主进程 3.15 不用，worker 3.13 用），
`requires-python` 覆盖 3.13；`onnxruntime` 那套不受影响。

### 落地内容

| 文件 | 内容 |
|---|---|
| `backends/xllamacpp/worker_side.py` | `CommonParams` + `Server` + `handle_systemone`；三类问题归一化；结果转 `{value, probabilities, confidence, score}` |
| `backends/install_spec.py` | 新后端 `xllamacpp`（`formats=gguf`、`capabilities=decision`、worker 3.13） |
| `catalog/models.py` | `backends_for(format, capabilities)`：**决策 + gguf → xllamacpp**，其余按格式；`ModelEntry.backends_of()` |
| `worker/main.py` | `decision.decide → decision.result`；异常转 `decision.error` |
| `scheduler._load_model` | 后端由「能力 + 格式」选，不按名字猜 |
| `page.py` | 卡片 `backends` 走 `backends_of`，决策模型显示 `xllamacpp` |

### 刻意没做的（§4.12 明确）

- **不预置推荐模型**：没在中文群聊门控样例上实测过，不凭榜单写推荐；页面标「未验证」。
- **不写 `decision.toml`**：`mode` / `model` / 阈值 / 攒批都在 S11。
- 普通 chat GGUF 不能声明 `decision` 能力——`backends_for` 只在能力里含 `decision` 时才换后端，
  而能不能真跑由 llama.cpp 在加载时拒绝，不是我们猜。

### 顺带修正

`worker` 的 `_dispatch` 对**未预期异常**的默认错误码从 `model.error` 改为 `worker.error`：
普通 `RuntimeError` 属于 worker 内部故障，不是模型问题；与 chat 线程里的处理保持一致。

## 20. 收尾补齐（DoD 逐条复核后）

按 `S5-local-inference.md` 逐条复核发现 6 处硬缺口 + 5 处出入，已全部补齐：

| 缺口 | 出处 | 落地 |
|---|---|---|
| 日志脱敏 / `[chat]` 频道 | §12、DoD 13 | `infra/logging.py`：`sk-` / `Bearer` / `api_key=` → `[REDACTED]`，超长截断标 `…[+N]`，`[chat]` 行可整体关闭 |
| 删除引用检查 | §3、§4.29 | `catalog.references_to()`；被 `default_embedding_model` / `decision.model` 引用时拒绝删除，`--force` 放行 |
| 离线模式 | §3 | `runtime install` 与模型下载都在**联网前**拒绝，给可操作提示 |
| sha256 校验 | §4 | 推荐清单写入 4 个文件的上游校验值（取自 ModelScope 文件 API，2026-12-02）；坏文件**整份重下**而不是在坏文件上续传 |
| 同模型二次 load | §7 | 改为**拒绝**（`busy.model_loading`），不再静默复用；换 artifact 才走「卸载再加载」 |
| `trust_remote_code` | §12 | worker 环境**不传**任何相关变量；高级选项只允许具体加载参数、写入必须记日志 |
| `umask 077` / CPU `nice` | §12 | worker 启动窗口 `umask(0o077)`；Linux 下 `preexec_fn` 调 `os.nice(+5)` |
| 状态机 / 看门狗 / 窗口 | §5、§7、§12 | `loading` / `failed` / `unloading` 真的置位（`snapshot.pending` 可见）；看门狗线程 5 s × 3 次判僵死；`restart_window_s` 生效（窗口外计数归零） |
| 四层显示 | §4 | `aris inference models list` 带出 `backend/runtime` 变体；`ModelEntry.backends_of()` 决策模型走 `xllamacpp` |
| 质量档截断 | §8 | Matryoshka `truncate_dim` 进 `EmbeddingMeta`，worker 在归一化**之前**截断；311M 声明 768 → 384 |
| 基准脚本 | §13 | `scripts/bench.py`（不设阈值、不进 CI、写 JSON 历史） |
| CI integration | §13 | 装 ONNX 运行时 + 下 Granite R2 + 真模型冒烟（384 维 / 归一化） |
| 文案走 `t()` | §16 | 41 个 `code` 全部有中英文案；`i18n.error_text()` 缺 key 时回退技术原文 |

### 用户**没做**的部分（有意为之）

- **本地模型页 = S8**：S5 §11 的页面结构是给画图用的，页面由开发者设计；S5 只交数据接口
  `inference.page.overview`。已记进 `todolist.md`（含自定义模型界面）。
- **`decision.toml` 与门控 = S11**：§4.12 明确。

### 收尾时发现的额外事项

- **`store/embedding` 的 Bekko provider 已退役**（§3「配套」要求）：`local.py` 沦为占位，
  调用即报错并指回 `inference`；`store.conf` 删掉 `embedding_provider` / `local_model` /
  `truncate_dim`（这些参数迁到 `inference.toml`）。
- **自定义模型添加**：`aris inference models add --repo/--file`，元信息（维度 / pooling / 前缀 /
  `max_length`）由调用方给全；拿不到的字段由 worker 加载后探测校正，**不猜默认值**。
