# Aris Embedding（本地 embedding 契约）

> 状态：契约
> 代码入口：`src/aris/store/embedding/`、`src/aris/infra/components.py`；**本地模型体系 `src/aris/inference/`**（S5）
> 事实查看：`aris store info` / `aris store embed`、`aris components list`、`aris inference ...`
> **v1.0.0 / `S5` 前本文里 Bekko 与 Granite 的边界按「当前 vs 将要取代」读；在 v1.x 文档重置之前，本文件不完全可信，仍要对照 `v1.0.0-plan.md` §4.6 / §4.29 + `docs/process/v1/S5-local-inference.md` + 代码。**

## 0. 分层澄清：Embedding ≠ 检索

- **Embedding 提供方只负责「文本 → 向量」**，这是唯一职责。
- **向量检索由 PostgreSQL + pgvector 执行**（ANN 索引、相似度排序），与提供方无关。
- 切换向量生成这一层，**数据库与检索链路始终在本地，架构不变**。
- **不同 provider 维度不同，不定死 384**；**一个表内只能有一种维度**；多 provider 并存 = 多张表；**库绑模型身份**；**换模型 / 换维度必须影子表全量重建 + 原子切换**。
- **`store` 只留表结构 + 向量读写；`store.embed` 经总线取向量；`memory` / `knowledge` → 总线 → `store`，不许反向**。

## 1. 模型：**当前 Bekko，将要被 Granite R2 取代**

- **当前代码用 Bekko a25m**（`hotchpotch/bekko-embedding-v1-a25m`；`infra.components.BEKKO_A25M`；`store.embedding.LocalBekkoProvider`；`store.conf.local_model`）。**不是已经被 Granite 取代。**
- **v1.0.0 / `S5` 起将要被 `granite-embedding-97m-multilingual-r2`（Granite R2，IBM）取代**：**推荐默认**，**不锁死单一模型**，**不是写死在代码里的唯一模型**，**不定死 384**。**`granite-embedding-311m-multilingual-r2` @384 Matryoshka** 质量档。
- **`S1` 不钉 `BEKKO_A25M` 唯一 / 不定死 384**；**`S5` 切 Granite + `store/embedding` 的 Bekko provider 退役，向量计算挪进 `inference/backends/`，`store` 只留表结构 + 向量读写，`LocalBekkoProvider`/`BEKKO_A25M*` 重命名，`SERVE` 对齐**；**`S1` / `S5` 不冲突**。
- **维度随模型 / artifact**；**Granite R2 恰好 384，`@384` 仅质量档**；**不硬编码 `BEKKO_A25M_DIM`**。
- **pooling / prefix from artifact**；**Granite 是 ModernBERT + CLS pooling，不是 Bekko 的 mean pooling**；**raw ONNX Runtime**；**换模型重新向量化**。（Bekko 无需加前缀；Granite 以 artifact 声明为准。）
- **本地模型体系 `inference` 不是只为 embedding**（chat + embedding + decision + worker + `inference.backends` + `inference.embed` + `local/<model>` + `<data>/models` + `<data>/runtime` + `<data>/config/inference.toml`）。

## 2. 本地运行（已实测通过；落地前仍会变）

- 本机进程内推理。**OpenVINO CPU** / **ONNX Runtime**；x86_64 用 OpenVINO；**GPU 闸门**；v1 本地只保证 Linux x86_64。
- **不要装 CUDA 版 torch**：`uv pip install torch --index-url https://download.pytorch.org/whl/cpu` / `torch-cpu`。**torch 与 torchvision 同锁 PyTorch CPU 源**（`[tool.uv.sources]` + explicit index），否则 `operator torchvision::nms does not exist`。
- **OpenVINO 后端要求 `transformers<5.1`**（sentence-transformers 5.x 默认拉 5.x，需显式锁）；**`sentence-transformers>=5` + `optimum[openvino]` + `openvino>=2025`**。
- **模型缓存 `<data>/models/`，`HF_HOME` 指向项目内 `<data>/models/`**，不散到 `~/.cache`。
- **实际加载锁 HF commit revision**（不跟 `main` / floating tag；`infra/components.py` 收口；`S1` 不重复版本常量）。
- **embedding 栈放 `pyproject.toml` dependency-group `embedding` + `[tool.uv] default-groups`**；`uv sync` 默认装；`uv sync --no-default-groups` 轻量；**代码懒加载**。
- 当前 Bekko 实测（后续会换 Granite）：**~10ms 中位、日常 CPU 5.3%、内存 ~1.5 GiB、批量 ~324 docs/s** 等**只作事实，不作合同**。

## 3. 接口

```python
class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...
    @property
    def dimension(self) -> int: ...
```

- `embed(texts) -> list[vector]`；**维度运行期取 `dimension`，不写死 384**。
- **预热失败只降级不挂 serve**；`store.embed` 经总线。
- **不做冷记忆分层 / 取消「冷侧 BGE-M3」**；**不做 `hot_memories` / `cold_memories` 双库**；一个表一种维度。

## 4. 旧库与迁移

- **v1.0.0 是首个带记忆系统的版本，没有旧版本可迁移**；**迁移兼容 `v1.0.0`（含）之后才保证**。
- **本机之前那些旧库直接删**；**切换到 Granite R2 旧库直接删表重建**（当前只有测试数据）。
- **迁移方法保留**：库绑模型身份 + 影子表全量重建 + 原子切换 + 重新向量化；**不原地改维度、不混用**；**pre-1.0 不做迁移兼容**。
