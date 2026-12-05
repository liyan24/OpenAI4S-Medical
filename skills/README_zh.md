# 内置 Skills

[English](README.md)

本目录树共暴露 28 个内置 Skill，面向 PostgreSQL HIS + Neo4j 中医科研助手，并保留通用统计、文献、写作、图表与远程计算工作流。Skill 是代码与运维知识组成的 recipe，而不是 provider 的 JSON Tool。只有被选中的 `SKILL.md` 和可选 `kernel.py` sidecar 才会加载。

## 安装

有 Node 18+、且 `PATH` 上有 `git` 时，可安装当前仓库目录：

```bash
npx github:PKU-YuanGroup/OpenAI4S install --all --target claude
npx github:PKU-YuanGroup/OpenAI4S install tcm-his-schema tcm-graph-queries --dir ./my-skills
```

`--target claude` 写入 `~/.claude/skills`；`--dir <path>` 写入指定目录。写入前可用 `--dry-run` 查看计划。已经安装 OpenAI4S 时，wheel 自带这些内置 Skill，无需另行安装。

## 子目录

| 目录 | 职责 |
| --- | --- |
| [`audit-dataset/`](audit-dataset/) | 检查表格数据的 schema 漂移、缺失、重复、类别不平衡与实体泄漏。 |
| [`did-analysis/`](did-analysis/) | 经审计的双重差分、事件研究、安慰剂检验与有界分批设计。 |
| [`evaluate-model/`](evaluate-model/) | 留出集分类/回归评估与确定性 bootstrap 区间。 |
| [`evidence-constrained-writing/`](evidence-constrained-writing/) | 建立分析清单与证据声明，核验论文数值/媒体，并最多进行两轮定点修复。 |
| [`evidence-walkthrough/`](evidence-walkthrough/) | 端到端科研参考流程，产出版本化 Artifact 与可导出证据包。 |
| [`example_stats/`](example_stats/) | 纯标准库描述统计，也是用户自撰 Skill 的示例。 |
| [`figure-composer/`](figure-composer/) | 组合并审查出版级多面板图。 |
| [`figure-style/`](figure-style/) | 图表正确性、可读性与渲染后核验规则。 |
| [`is-qualitative-analysis/`](is-qualitative-analysis/) | 访谈与案例编码及有界的一致性诊断。 |
| [`is-research-design/`](is-research-design/) | 信息系统研究设计、构念、竞争解释与评估计划。 |
| [`is-survey-measurement/`](is-survey-measurement/) | 问卷构念、题项编码、测量模型、信度与不变性。 |
| [`literature-review/`](literature-review/) | 检索、核验并综合科学文献，不编造引用。 |
| [`panel-data-preprocessing/`](panel-data-preprocessing/) | 构建并审计实体—时间面板数据，显式记录清理与窗口检查。 |
| [`paper-narrative/`](paper-narrative/) | 审查论文与整组配图共同讲述的叙事主线。 |
| [`pdf-explore/`](pdf-explore/) | PDF 一次解析后进行跨章节搜索、映射与提取。 |
| [`plan-ml-experiment/`](plan-ml-experiment/) | 用防泄漏划分边界规划可复现机器学习实验。 |
| [`remote-compute-nvidia/`](remote-compute-nvidia/) | 通过统一 job 契约向自托管或托管 NVIDIA NIM 提交 GPU 任务。 |
| [`remote-compute-ssh/`](remote-compute-ssh/) | 在 SSH 或 SLURM 主机上提交、轮询、回收与恢复任务。 |
| [`tcm-cohort-builder/`](tcm-cohort-builder/) | 构建中医真实世界队列并记录 CONSORT 式纳排数量。 |
| [`tcm-graph-queries/`](tcm-graph-queries/) | 中医图谱与患者轨迹的参数化 Neo4j Cypher 模板。 |
| [`tcm-his-schema/`](tcm-his-schema/) | PostgreSQL HIS 白名单临床表的数据字典与 SQL 指南。 |
| [`tcm-paper-writer/`](tcm-paper-writer/) | 基于真实检索证据与 Artifact 撰写中医真实世界 IMRaD 论文。 |
| [`tcm-prescription-mining/`](tcm-prescription-mining/) | 分析处方频次、关联、聚类与经典方匹配。 |
| [`tcm-rws-stats/`](tcm-rws-stats/) | 中医真实世界研究的观察性描述统计与组间比较。 |
| [`tcm-syndrome-analysis/`](tcm-syndrome-analysis/) | 分析证型分布、共现网络与时序转移。 |
| [`text-features/`](text-features/) | 将自由文本行转换为校准数值特征并做防泄漏评估。 |
| [`using-model-endpoint/`](using-model-endpoint/) | 在受限推理工作流中调用已注册模型 endpoint。 |
| [`volcengine-datapro/`](volcengine-datapro/) | 发现并调用已配置的火山引擎 DataPro 专业数据集检索工具。 |

## 在架构中的位置

- `openai4s/skills_loader/` 发现这些目录。内置 Skill 只读，并在与可写用户 Skill 重名时优先。
- 含 `COLLECTION.json` 的通用 collection 机制仍然保留：成员位于下一层，通过 `list_skills` 分页枚举；loader 不硬编码任何具体集合名。
- `kernel.py` sidecar 只放定义，使用前经过编译检查，且不得给 core 引入强制依赖。
