# TCM Graph Queries Skill

Neo4j 中医知识图谱的参数化 Cypher 模板集：证→方→药传导链、疾病-证型-症状
共现子图、患者就诊轨迹（`下一次就诊` 链）、医生处方风格画像。明确分工：
路径/轨迹类查询走图库，共现统计走 SQL。


## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：图骨架、四个参数化 Cypher 模板、参数化安全约定与图/SQL 口径分工。 |
