# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

- **本地模型、记忆、消息平台三个页面的入口已出现在侧栏**（「连接」分组）。
  页面目前是骨架：能打开、布局就位、空态完整，功能随后续版本逐一接入。

### 改进

- **界面样式全面重做**：所有页面的视觉统一到一套设计 token（颜色、圆角、阴影、动效），
  深浅色与 6 组强调色切换更彻底；侧栏底部的主题入口改成常驻图标，点开即可切换。
- **样式文件体积减少一半以上**（未压缩 85 KB → 37 KB），页面打开更快。
- 侧栏新增「仪表盘」入口；并移除一条点开就 404 的「模型管理」死链（模型管理本来就在提供商页里）。

### 修复

- 知识库页在数据库未运行时会报错而不是显示可读提示。

### 升级注意

- 不需要额外操作：产物已随包发布，`uv sync` 后直接启动即可。

## [0.6.0] - 2026-12-02

### 新增

- **本地模型**：`aris inference` 命令族——`status` / `hardware` / `backends` / `runtime install|list|remove` /
  `models add|list|recommended|remove` / `load|unload|ps`。模型、推理后端与运行时全部由 Aris 管理，
  不占用任何端口。
- 本地推理支持 **ONNX Runtime**（embedding）与 **llama.cpp**（对话）两条路径，
  运行时装在 `<data>/runtime/` 的隔离环境里，不污染主程序。
- **推荐模型一键装好**：`aris inference models add granite-embedding-97m-multilingual-r2`
  自动下载、校验并写好推理参数（维度 / pooling / 前缀），无需手工配置。
- 自定义模型同样可加：`--repo`（网络下载）或 `--file`（本地导入）。
- **GitHub 下载加速**：`<data>/config/network.toml` 的 `github_proxy` 填一个加速地址即可，
  留空则直连。只影响下载类链接，不影响 API 与网页。
- 设置页新增「登录密码」页面；`aris web password set|clear` 可从命令行改。

### 改进

- **知识库与记忆的向量计算改由独立进程完成**：主程序不再依赖本地推理库，
  启动更快、体积更小；模型不可用时只降级该功能，不影响其他部分。
- **知识库绑定 embedding 模型身份**：换了模型会明确提示需要重建，而不是静默产出越来越差的结果。
- `aris tools` 之外的命令也统一了中文错误提示（41 类错误码）。
- 设置页新增「本地模型」分类（下载源 / 镜像 / pip 索引 / 线程 / 预算 / 空闲卸载 / 重启）。

### 修复

- **WebUI 登录密码不再明文存储**：改为 scrypt 哈希（`ARIS_WEBUI_PASSWORD_HASH`）。
  旧配置的明文 `ARIS_WEBUI_PASSWORD` 仍可登录，但启动时会提示迁移——**该兼容项将在未来版本移除**。
- 「提供商 → 同步模型」在缺少 API key 时不再报 Internal Server Error，改为显示可读提示。
- 知识库 / 备份页在数据库未运行时不再卡顿数秒。
- 便携数据库迁移到新路径后无法启动的问题。
- WebUI「登录密码」页的侧栏高亮错误；「关于」页标题位置。

### 升级注意

- **本地 embedding 需要单独安装运行时**：升级后首次使用知识库或记忆前，先执行
  `aris inference runtime install onnx_runtime --variant cpu`，再
  `aris inference models add granite-embedding-97m-multilingual-r2`。
- **知识库向量需重建**：embedding 实现已更换，旧向量不可继续使用；
  重建前请先备份 `<data>/`。
- 国内直连 PyPI 较慢时，可在 `<data>/config/inference.toml` 设置 `pip_index` 镜像。
