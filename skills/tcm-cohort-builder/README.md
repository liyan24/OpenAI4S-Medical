# TCM Cohort Builder Skill

真实世界研究的队列构建 Skill：按科室/诊断（中医/西医）/证型/日期范围筛选
就诊与患者，逐步记录 CONSORT 式纳入排除流程数字，产出 `cohort_visits.csv`
与 `cohort_flow.json` 两个 Artifact。是处方挖掘、证候分析、RWS 统计等下游
Skill 的公共第一步。


## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：纳排口径确认、分步筛选 SQL 模板、流程数字记录与 Artifact 约定。 |
