# 信息系统研究设计 Skill

把信息技术的具体机制或设计原则连接到可论证的研究设计。本适配合并了 Bryce Wang 的 Awesome-Journal-Skills 中理论发展与研究方法两个配方，提供本地规划流程及尚未填写的“主张—证据”工作表；不运行估计器，也不要求新增 Python 依赖。


## 范围与复用

用于行为、信息系统经济学、组织或设计科学研究问题。文献检索、面板预处理与 DiD 估计继续使用现有的 `literature-review`、`panel-data-preprocessing` 和 `did-analysis`。机器学习评估复用已有实验与评估技能。方法检查表是指导，不是运行时强制完成门控。

## 来源与许可

[`UPSTREAM.json`](UPSTREAM.json) 记录来源版本及原始文件哈希；[`LICENSE`](LICENSE) 原样保留 Bryce Wang 的 MIT 许可。本适配移除了上游期刊页数规则及不可用的 StatsPAI/Stata MCP 调用，加入 OpenAI4S 路由和明确为空的工作表，并合并重复的理论与设计指导。`origin: openai4s` 表示随项目内置分发，不代表原创作者。这是社区维护的指导，不是 MIS Quarterly 官方技能。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 发现说明、研究设计流程、既有技能路由及可运行的产物示例。 |
| [`design-template.json`](design-template.json) | 尚未填写的研究设计和主张—证据工作表，明确标记证据缺失。 |
| [`UPSTREAM.json`](UPSTREAM.json) | 固定上游版本、来源文件哈希与适配记录。 |
| [`LICENSE`](LICENSE) | 与上游逐字节一致的 MIT 许可证。 |

配方用 `host.skills.read` 读取资源，通过 `host.write_file` 保存草稿。保存工作表不代表理论已验证、研究已预注册或因果效应已建立。
