# S14 i18n 收口 + 公开 + 正式发布

> 状态：未开工（契约正文已就位；施工任务待开工前重写）
> 代码入口：`src/aris/locales/`、`CHANGELOG.md`、`.github/workflows/`
> 事实查看：`aris config show`、`bash scripts/release-check.sh`

## 1. 一句话

v1.0.0 的最后一站：CLI 中英切换走查、宣传、`v1.0.0` 正式发布（PR 流程）。

## 2. 契约正文（自 `v1.0.0-plan.md` 搬入）

> WebUI 的关于页 / 版本检测与更新提示 / 彩蛋已在 S12 交付（契约见 `S12-webui.md`）；本文件保留 §4.18 发布线与公开。

### §4.18 发布线与公开

- 发版流程见 AGENTS §8 / `docs/dev-flow.md`：`release/vX.Y.Z → main` 单 PR，合并后 tag，再 PR `main → develop`
  回合并；alpha 只在 develop。
- CHANGELOG 规则：根 `CHANGELOG.md` 只留 `[Unreleased]` + 最新版本，旧版本归档 `changelogs/`。
- CI/CD：tag 触发构建与发布；**文档站随发版构建 → v1.1**。
- 渠道发布（2026-11-01 定）：

| 渠道 | tag | GitHub Release | 方式 | 产物 |
|---|---|---|---|---|
| alpha | `alpha-vX.Y.Z`（develop） | pre-release | 自动发布，notes 取 `[Unreleased]` 快照 | 无（源码） |
| beta | `beta-vX.Y.Z`（main） | pre-release | 自动发布 | 有 |
| 正式 | `vX.Y.Z`（main） | draft → 人工发布 | 人工核对 notes + 产物后发布 | 有 |

GitHub 的 `latest` 自动指向最新非 pre-release；alpha / beta 不会抢 latest。
- **宣传与公开节奏（2026-11-03 定）**：**正式版发布时一次性公开**（公告 + 视频），alpha / beta 阶段
  不对外宣传；**宣传视频由开发者本人制作**，不外包、不找素材拼贴。**域名与文档站 → v1.1**。
- 关于页、彩蛋与版本检测页面已随 S12 交付（见 `S12-webui.md`）。
- 组织与对外名已定为 `aris-project-ai` / `Aris Lyra`（仓库 `Aris-Lyra`），URL 与元数据已同步。
- **许可合规（2026-11-01 定）**：本项目设计**大量借鉴 AstrBot（AGPL-3.0）**，PDF 用 **PyMuPDF（AGPL）**，
  因此采用 AGPL-3.0-or-later 是合规选择；`NOTICE` 除第三方依赖外，增加「设计来源与参考项目」一节；
  WebUI 关于页的源码链接与参考项目清单随 S12 页面交付（§13 网络交互要求）。

---

## 3. 待收口项

- **HTTP 请求日志的采样 / 展示细化**：当前只保留 4xx / 5xx 在控制台（2xx / 3xx 降 DEBUG）；更细的日志控制留到本批或 S13 收口。

- **模型提示词英文版（顺 i18n）**：中文提示词常量的英文版本随 i18n 一起评估，见 `todolist.md` #60。
- **取消多配置档（配置项切换）**：砍掉多档机制，配置收回单套 config/*.toml。理由与迁移口径见 todolist.md #59；开工前与开发者确认存量配置处理方式后再动手。
