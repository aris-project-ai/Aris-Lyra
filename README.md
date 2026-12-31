<p align="center">
  <img src="assets/banner.png" alt="Aris Lyra" width="720">
</p>

<h1 align="center">Aris Lyra</h1>

<p align="center"><strong>Beta Lyra v0.8.1.1 Cross 发布</strong></p>

<p align="center">基于大语言模型的赛博生命。</p>

<p align="center">
  <a href="#快速开始">快速开始</a> · 
  <a href="#能做什么">能做什么</a> · 
  <a href="#数据与备份">数据与备份</a> · 
  <a href="#文档与参与">文档与参与</a>
</p>

<p align="center">
  <a href="COPYING"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-76bad9" alt="License"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.15%2B-blue" alt="Python"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/beta-v0.8.1.1-8b5cf6" alt="Beta"></a>
  <a href="https://github.com/aris-project-ai/Aris-Lyra/actions/workflows/ci.yml"><img src="https://github.com/aris-project-ai/Aris-Lyra/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
</p>

> 当前处于 beta 验证通道（正式版前的候选版，含 PostgreSQL 与 embedding 完整测试）；v1.0.0 之前接口与数据格式可能变动，介意的话先别接自己的数据。

## 能做什么

- **在消息平台里对话**：接入微信 ClawBot 与 Matrix，扫码绑定即可收发文本；角色按自己的判断决定回不回，不是有求必应的问答机器人。
- **有历史的人**：每个角色独立人设、会话与记忆库（AMS），支持 full（PostgreSQL + pgvector）与 lite（SQLite）两种后端。
- **带上自己的资料**：知识库支持多格式摄入与检索，搭配内置工具与技能扩展能力边界。
- **按需启动、只占该占的资源**：优先使用系统 PostgreSQL；系统不满足要求或没有系统 PG 时，WebUI 提示安装或一键安装便携版，不会静默下载。便携 PG、本地模型运行时与记忆按实际消费者决定何时启动。
- **一个 WebUI 管全部**：正常操作全程只有启动需要命令行，配置、记忆、知识库、技能、平台登录与备份都在管理后台完成。

## 快速开始

环境要求：Linux、uv、Python ≥ 3.15。Windows 用户推荐使用 WSL2；macOS 尚未测试。

源码启动：

```bash
uv sync && uv run aris serve
```

打包版（AUR / deb / Gentoo ebuild）启动命令为 `arisl serve`。
启动后打开 `http://127.0.0.1:9690` 进入 WebUI，其余配置与运维都在页面里完成。
想每次启动都拉起便携 PG 与本地模型，可在 `data/config/serve.toml` 设 `startup_mode = "always"`。

## 数据与备份

一切运行时数据都在 `<data>/`（不进 git，首次启动自动创建）：

- `<data>/config/` —— 配置与密钥（`secrets.toml` 权限 0600）；缺失时从随包模板播种
- `<data>/pgdata/` `<data>/pg/` —— PostgreSQL 数据目录与便携实例
- `<data>/memory/` `<data>/characters/` `<data>/knowledge/` `<data>/skills/` —— 记忆库、角色、知识库资料与用户技能
- `<data>/models/` `<data>/runtime/` —— 本地模型与隔离推理运行时
- `<data>/logs/` `<data>/state/` —— 日志与单实例锁等运行时状态

正式备份用 `uv run aris backup create`（带版本与校验），恢复用 `uv run aris backup restore`；
也可把 `<data>/` 整个拷到新位置。新机 `git clone` 后带上 `<data>/` 再 `uv run aris serve` 即可。

## 进阶命令

<details>
<summary>诊断、部分启动与救援命令</summary>

```bash
uv run aris serve --dry-run                 # 只做体检并打印启动清单
uv run aris serve --only store.db           # 只拉起数据库
uv run aris serve --skip webui,store.embed
uv run aris doctor                          # 环境与依赖自检
uv run aris tui [消息]                      # 终端调试对话，不会自动拉起数据库和嵌入模型
uv run aris info                            # 版本 / 路径 / 环境事实
uv run aris config path|list|show|validate|env
uv run aris modules list|status|enable|disable
uv run aris llm list|check|test|fetch|missing
uv run aris db init|start|stop|status|migrate|psql
uv run aris knowledge add|list|remove|search|reindex
uv run aris skills import|list|delete
uv run aris web                             # 仅启动 WebUI
```

完整用法见 `aris -h` 与 `aris {doctor,llm,web...} -h`。

</details>

## 文档与参与

- 变更记录：[CHANGELOG.md](CHANGELOG.md)（最新版本；历史版本在 [changelogs/](changelogs/)）
- 开发流程与提交规范：[docs/dev-flow.md](docs/dev-flow.md)
- 运行时事实以 `aris info` / `aris config list` / `aris modules list` 为准，命令帮助见 `aris -h`
- 目前文档与标准仍在完善，欢迎通过 Issue 与 Pull Request 参与

## 许可证与致谢

本项目以 **AGPL-3.0-or-later** 发布，全文见 [COPYING](COPYING)。
第三方依赖与设计参考项目的许可信息见 [NOTICE](NOTICE)。

设计和功能上参考过的项目：

- [AstrBot](https://github.com/AstrBotDevs/AstrBot)
- [AIRI](https://github.com/moeru-ai/airi)
- [deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- [opencode](https://github.com/anomalyco/opencode)

## 缘起

2026-07 看了 Neuro-sama 后萌生了自建的想法；恰逢 Agentic 爆发，于是，在 AI 的辅助下，本项目诞生了。
