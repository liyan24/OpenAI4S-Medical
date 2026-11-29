# TCM Prescription Mining Skill

处方用药规律挖掘 Skill：用药频次（按就诊覆盖去重计数）、药-药与证-药关联
规则（support/confidence/lift）、经典方匹配（`matched_formula`/`match_score`）
概况。关联规则为纯 pandas 实现，大表在 SQL 侧聚合、规则在内核计算，只把
摘要表写成 Artifact。


## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：何时用、输入、一个 cell 的计算流程、Artifact 约定与合规边界。 |
| [`kernel.py`](kernel.py) | `herb_frequencies` / `association_rules` / `cross_association_rules` / `formula_match_summary` 的惰性 pandas 实现。 |
