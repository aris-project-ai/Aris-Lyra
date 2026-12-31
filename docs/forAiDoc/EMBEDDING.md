# Aris Embedding（本地 embedding 契约）

> 状态：契约
> 代码入口：`src/aris/store/embedding/`、`src/aris/inference/`、`src/aris/store/`
> 事实查看：`aris store info` / `aris store embed`、`aris inference status|models`、`aris components list`

## 0. 分层澄清：Embedding ≠ 检索

- **embedding 提供方只负责「文本 → 向量」**；向量检索由 PostgreSQL + pgvector 执行（ANN 索引、相似度排序），与提供方无关。
- **向量计算在 `inference` 的独立 worker 里，不进主进程**；`store` 只留表结构 + 向量读写，`store.embed` 经总线取向量；`memory` / `knowledge` → 总线 → `store`，不许反向。
- **不同模型维度不同，不定死 384**；**一张表只能有一种维度**；**库绑模型身份**；换模型 / 换维度必须影子表全量重建 + 原子切换。

## 1. 模型

- 推荐默认 `granite-embedding-97m-multilingual-r2`（Granite R2，IBM，Apache-2.0，384 维）；`granite-embedding-311m-multilingual-r2` @384 Matryoshka 为质量档。
- **不锁死单一模型**，维度、pooling / prefix 一律从模型 artifact 元信息读，**不写死、不设兜底默认值**。
- `inference` 不是只为 embedding（chat + embedding + decision + worker + `inference.backends` + `inference.embed` + `<data>/models` + `<data>/runtime` + `<data>/config/inference.toml`）。

## 2. 本地运行

- 推理后端 / 运行时装进 `inference` 的独立 worker venv（Python 3.13），**重依赖不进主进程 `[project.dependencies]`**，也不随主进程 `uv sync` 安装；缓存与 HOME 收进 `<data>/`。
- **实际加载锁 HF commit revision**（不跟 floating tag）；运行时与模型未配置时，带 `embedding` 标记的测试跳过；配置了却算不出向量必须报错，不能静默跳过。
- `ARIS_REQUIRE_EMBEDDING=1`（CI 集成档）要求真探测一次，缺了直接失败。

## 3. 接口

```python
class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...
    @property
    def dimension(self) -> int: ...
```

- `embed(texts) -> list[vector]`；**维度运行期取 `dimension`，不写死 384**。
- **预热失败只降级不挂 serve**；`store.embed` / `store.embed_dimension` / `store.embed_status` 经总线。
- **不做冷记忆分层 / 不做 `hot_memories` / `cold_memories` 双库**；一个表一种维度。

## 4. 旧库与迁移

- **v1.0.0 是首个带记忆系统的版本，没有旧版本可迁移**；迁移兼容自 `v1.0.0`（含）之后保证，旧库直接删表重建（当前只有测试数据）。
- **迁移方法保留**：库绑模型身份 + 影子表全量重建 + 原子切换 + 重新向量化；**不原地改维度、不混用**。