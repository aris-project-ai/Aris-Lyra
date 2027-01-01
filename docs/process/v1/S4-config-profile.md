# S4 多配置档

> 状态：已移除（配置档整体撤下，随 `alpha-v0.8.2` 发；本文只写最终状态与指针）
> 契约：`docs/forAiDoc/CONFIG.md`（配置体系当前契约）
> 事实查看：`aris config path|list|show|validate|env`

## 1. 最终状态

S4 落地的多配置档（每档一个 `<data>/config/<cfid>/` 目录 + `<data>/config/active` 指针、
随档 / 全局双清单、三级路径解析）**已整体移除**，配置回到单层平铺：

- 读取：`<data>/config/<file>.toml` → 随包种子模板（`infra/toml.config_path()` 两步收口）。
- 播种：`infra/paths.CONFIG_FILES` 固定清单幂等播种到根（只补缺失、不覆盖用户改动；
  `secrets.toml` 置 0600；`decision` / `skills` 等暂未播种的模板只作缺省回退）。
- 旧档目录检测：启动时 `config/` 下若仍有子目录，记 warning 提示文件不再生效、
  需手动合并回根后删除目录。
- 随移除一并清理：`aris config profile` 子命令、WebUI 配置档页与设置页切换器、
  `config_items` 的 `scope` 字段、备份 manifest 与文件名里的 cfid、恢复自检的 active 检查。
- 备份文件名：`<版本>-<时间戳>.tar.<压缩后缀>`；旧备份包仍可恢复（旧 manifest 多出的
  `cfid` 键被忽略）。

升级操作（手动平铺一次）与原因见根 `CHANGELOG.md` 的「升级注意」；
当初为何引入、设计与坑的来龙去脉见 git 历史与本文件的历史版本。
