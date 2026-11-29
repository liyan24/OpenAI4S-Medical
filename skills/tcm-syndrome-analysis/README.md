# TCM Syndrome Analysis Skill

证候分析 Skill：证型分布统计（区分 `is_stage` 分期标签）、证-症-药共现网络
（networkx Louvain 社区发现，缺依赖时退化为共现度数表并显式声明）、
基于 `visit_seq` 自连接的证候时序转移。产出分布表、社区/共现表、转移表三
类 Artifact。


## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：分布/共现网络/时序三段 sidecar 调用模板、退化路径说明、Artifact 约定。 |
| [`kernel.py`](kernel.py) | `cooccurrence_edges` / `network_communities` / `syndrome_transitions` 的惰性 pandas（+可选 networkx）实现。 |
