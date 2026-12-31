<p align="center">
  <img src="assets/banner.png" alt="Aris Lyra" width="720">
</p>

<p align="center">
  <a href="COPYING"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-76bad9" alt="License"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.15%2B-blue" alt="Python"></a>
</p>

> ## 跨越版本 Alpha Lyra v0.8.0.1 发布
>
> uv sync && uv run aris serve : 一键启动</br>
> 接入了微信 ClawBot , 本版本是首个可在消息平台对话的版本</br>
> 底层大换血，切换至类似于宏内核的 MMCB(多模块通讯总线)，重构了/# 逻辑</br>
> v1.0 前接口与数据格式可能变动，介意的话先别接自己的数据。</br>

## 简介
在 2026-07 看了 Neuro-sama 后，萌生了自建的想法；恰逢 Agentic 爆发，于是，在 AI 的辅助下，本项目诞生了。
只不过不巧的是 DeepSeek Harness 与 dsh 插件的爆发，本项目显得有些迟滞。

## 快速开始

环境要求：Linux,uv,Python >= 3.15
对于 Windows 用户，推荐使用 WSL2。我们尚未对 macOS 进行测试。

### 启动
``` bash
uv sync && uv run aris serve
```

`aris serve` 默认按需启动：优先使用系统 PostgreSQL；系统不满足要求或没有系统 PG 时，WebUI 会提示安装 / 升级系统版或点击按钮安装便携版，不会自动下载。打包版启动命令为 `arisl serve`，正常操作全程只有启动需要命令行，其余配置与运维都在 WebUI 完成。想每次启动都拉起，可在 `data/config/serve.toml` 设 `startup_mode = "always"`。
`aris serve`  允许部分启动，例如:

``` bash
uv run aris serve --dry-run                 # 只进行体检并打印启动清单
uv run aris serve --only store.db           # 只拉起数据库
uv run aris serve --skip webui,store.embed
```

以及其他功能

``` bash
uv run aris doctor  # 自检
uv run aris tui    # 并不实用的TUI对话，不会自动拉起数据库和嵌入模型
```

## 其他命令
``` bash
aris info                     # 版本 / 路径 / 模块开关等环境事实
aris config path|list|show|validate|env   # 配置事实（只读，密钥脱敏）
aris modules list|status|enable|disable    # 模块开关（下一次启动生效）
aris llm list|check|test|fetch|missing    # 提供方与模型 / 缺失记录
uv run aris tui [消息]              # 单次对话
aris db init|start|stop|status|psql      # 手动操作数据库
aris knowledge add|list|remove|search|reindex  # 手动操作知识库
aris web                      # 仅启动 WebUI
```
其他用法见 `aris -h` 与 `aris {doctor,llm,web...} -h`。

## 数据与备份

一切运行时数据都在 `<data>/`（不进 git，首次启动自动创建）：

- `<data>/config/` —— 配置与密钥（`secrets.toml` 权限 0600）；缺失时自动从随包模板播种
- `<data>/pgdata/` `<data>/pg/` —— 便携 PostgreSQL 与其数据
- `<data>/models/` —— 本地 embedding 模型
- `<data>/logs/` `<data>/state/` —— 日志与运行时状态

正式备份用 `uv run aris backup create`（带版本与校验，恢复用 `aris backup restore`）；也可把 `<data>/` 整个拷到新位置（配置、密钥、数据库、模型都在里面）；新机 `git clone` 后覆盖 `<data>/` 再 `uv run aris serve` 即可。

## 文档与参与

- 变更记录：[`CHANGELOG.md`](CHANGELOG.md)（最新版本与未发布改动；历史版本在 [`changelogs/`](changelogs/)）
- 开发流程与提交规范：[`docs/dev-flow.md`](docs/dev-flow.md)
- 目前来讲，本项目的文档及标准均不完善，如需参与，建议使用 AI 辅助

## 许可证

本项目以 **AGPL-3.0-or-later** 发布，全文见 [`COPYING`](COPYING)。


第三方依赖与设计参考项目的许可信息见 [`NOTICE`](NOTICE)。

## 参考项目

设计和功能实现上参考过的项目（各自的许可与参考内容见 [`NOTICE`](NOTICE)）：

- [AstrBot](https://github.com/AstrBotDevs/AstrBot)
- [AIRI](https://github.com/moeru-ai/airi)
- [deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- [opencode](https://github.com/anomalyco/opencode)
