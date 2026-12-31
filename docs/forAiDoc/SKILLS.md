# Aris 技能（Skill）系统

> 状态：契约
> 代码入口：`src/aris/behavior/skills/`
> 事实查看：`aris services list`（`skills.*`）、`aris tools list`

## 目标与形态

给 Aris 一个**目录化、按需加载**的能力扩展机制：每个 skill 是 `src/aris/behavior/skills/<name>/` 下的目录，
包含 `SKILL.md`（frontmatter `name`/`description` + 使用手册）和可选的 `tools.py`（导出 `register(registry)`）与 `references/`。

- **动态按需加载**：不 import、不注册工具，直到模型激活该 skill。
- **激活幂等**：已激活的 skill 重复激活只返回正文，不重复注册工具。
- **三层渐进式披露**：L1 菜单（name + description，会话构造时注入 system prompt）→ L2 激活（SKILL.md 正文 + `tools.py` 工具，由 `activate_skill(name)` 触发）→ L3 `references/` 按路径读取（预留，未实现）。
- **SKILL.md 正文必须短**（≤500 行 / 5000 token）：只写主流程 + 路由 + 注意事项，细节拆到 `references/`；激活返回整篇正文不截断。

## 机制流程

1. 会话构造时实例化 `SkillManager(registry)`，把 `activate_skill` 注册进 `ToolRegistry`，菜单文本经 `skills.menu` 总线服务追加进 system prompt。
2. 模型依据菜单调 `activate_skill(name)`。
3. `SkillManager.activate` 加载 `SKILL.md` 全文，并装载 `tools.py` 中的工具（若有）；后续轮次自动携带新工具定义，工具失败由 registry 统一宽容降级。

## 如何写一个 skill

1. 建目录 `skills/<name>/`，写 `SKILL.md`：`name`（英文标识）+ `description`（一两句中文，说明何时启用，会被注入菜单）。
2. 正文写使用手册，保持简短；可选 `tools.py` 导出 `register(registry)`，工具命名带技能前缀避免冲突，数据写 `<data>/` 下。
3. 重启会话即被 `SkillManager` 发现，无需注册；外部 skill 保留原 LICENSE 与版权声明。

## 外部 skill 兼容性

已装入两个纯指令型 Anthropic 官方 skill（Apache 2.0，LICENSE 随目录保留）：`frontend-design`、`doc-coauthoring`。

- **frontmatter 完全兼容**：`name`/`description` 格式与解析器一致，额外字段（如 `license`）宽容忽略。
- **纯指令型开箱即用**：只含 SKILL.md，激活后模型直接按手册干活，无需工具装载。
- **脚本型暂不兼容**：依赖 `scripts/` 的 docx/pdf/pptx 等需要 bash 工具，而工具是注册式的；`references/` 读取工具未实现，故含子文件引用的 skill 不装入。
- **description 截断阈值**：菜单单条 description 放宽到 500 字符，避免长触发描述被截断导致漏判。

## 验证方法

- 单元：`SkillManager` 扫描 / 菜单 / 激活 / 幂等 / 不存在处理。
- agent loop 模拟：mock LLM 一轮 `activate_skill` + 一轮最终回答，验证「激活 → 手册回填 → 基于手册回答」闭环。
- 未激活不污染：新会话的工具表只含 `activate_skill` + 内置工具，不含 skill 工具。

## 演进方向（暂不实现，YAGNI）

- L3 references 读取工具：`skill_read_ref(name, path)`。
- skill 依赖 / 元数据拓展（version、author、pip 依赖等）。