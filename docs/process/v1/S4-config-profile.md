# S4 多配置档

> 状态：进行中（2026-11-30 起；完成后标「已完成」，`v1.0.0` 大体完成、`S14` 前再移入 `docs/archive/`）
> 契约：`docs/process/v1.0.0-plan.md` §3.2
> 代码入口：`src/aris/infra/profile.py`（核心）、`infra/paths.py`、`infra/toml.py`、`cli.py` 的 `config profile`
> 事实查看：`aris config profile list`、`aris config path`

## 1. 一句话

把「一套配置」变成「可切换的多套」：每档一个 cfid、一个目录，当前档由 `active` 决定。
这是 S10 多角色的前置，也是 S3 备份要能回滚的那次有风险改动。

## 2. 已定实现（2026-11-30）

| 决策 | 结论 |
|---|---|
| **放哪** | **`infra/profile.py`，不做成可关模块**——每个模块都要读配置，配置档若能被 modules.toml 关掉，其它模块就没法定位自己的配置（与 AGENTS §6 冲突） |
| `backup.toml` | **全局**（备份放哪是这台机器的事，不随角色） |
| 存量配置迁移 | **不做**——v1.0.0 前不保证可迁移性；旧平铺文件只记 warning 提示可手动删 |
| `active` 回退 | 缺失 → 播种 `normalconfig`；非法字符 → error + 回退；指向不存在 → warning + 回退 |
| 切换生效 | **S4 要求重启**；热生效 / 重启弹窗留 S8 |
| 新建档 | 以种子默认值新建，**不复制当前档** |

## 3. 随档 vs 全局

| 随档（`<config>/<cfid>/`） | 全局（`<config>/` 根） |
|---|---|
| `settings.toml` `modules.toml` `chat.toml` `search.toml` | `serve.toml` `webui.toml` `secrets.toml` |
| `logging.toml` `audit.toml` `notify.toml` | `providers.toml` `mcp.toml` `backup.toml` |
| `store.toml` `knowledge.toml` `tools.toml` | |

清单在 `infra/profile.py` 的 `PROFILE_FILES` / `GLOBAL_FILES`，是唯一真相源。

## 4. 路径解析顺序

`infra/toml.config_path()` 是唯一收口点：

1. 随档文件 → `<config>/<active cfid>/<name>`
2. 旧平铺位置 `<config>/<name>`（兼容读取，便于用户手动处理）
3. 随包种子 `src/aris/seed/config/<name>`

全局文件只查第 2、3 步；未知文件两个位置都试。

## 5. 目录结构

```text
src/aris/infra/profile.py     # 新增：ACTIVE_FILE / DEFAULT_CFID / PROFILE_FILES / GLOBAL_FILES
                              #       active_cfid / read_active / write_active / valid_cfid
                              #       list_profiles / create_profile / use_profile / rename_profile / remove_profile
                              #       ensure_default_profile / seed_global / warn_legacy_layout
src/aris/infra/paths.py       # 改：新增 profile_config_dir()；seed_config() 按随档/全局分流
src/aris/infra/toml.py        # 改：config_path() 三步解析
src/aris/infra/settings.py    # 改：_config_path() 委托 toml.config_path()
src/aris/cli.py               # 改：aris config profile list|use|new|rename|rm
tests/test_config_profile.py  # 新增 17 条
docs/process/v1/S4-config-profile.md
```

## 6. 任务与验收

- [x] `active` 读写与三级回退
- [x] list / use / new / rename / rm（默认档与当前档保护、cfid 校验）
- [x] 路径解析改造（随档 / 全局 / 旧平铺 / 种子）
- [x] 播种分流（随档进档目录、全局进根）
- [x] 旧平铺结构检测 + warning
- [x] CLI 全部命令；切换后提示需重启
- [x] `tests/test_config_profile.py` 17 条

| # | 判据 |
|---|---|
| 1 | 首次启动自动播种 `normalconfig`，随档文件在档目录、全局文件在根 |
| 2 | 切换档后读到的配置来自新档；全局文件不受影响 |
| 3 | 默认档不可删 / 不可改名；当前档不可删；非法 cfid 被拒 |
| 4 | `active` 缺失 / 非法 / 指向不存在都能回退到 `normalconfig` |
| 5 | `bash scripts/check.sh` 全绿 |

## 7. 已知坑

- **不要整文件重写 `cli.py`**：本轮与 S3 都因此把文件尾部截断。改它一律用 `edit` 单点替换
  或 `apply_patch`，并且改完立刻验证 `from aris.cli import main`。
- `infra/profile.py` 与 `infra/paths.py` 互相引用，**用函数内延迟 import** 打破循环。
- `seed_config()` 会先 `warn_legacy_layout()` 再播种：旧平铺文件读到也不删，只是不再生效。

## 8. 后续（不在 S4）

- S8：WebUI 配置档页（切换 / 新建 / 重命名 / 删除）+ 热生效与重启弹窗。
- S10：角色与配置档的绑定关系（每个角色用哪一档）。
