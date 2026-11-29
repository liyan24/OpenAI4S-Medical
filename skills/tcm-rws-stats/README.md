# TCM RWS Stats Skill

真实世界研究统计 Skill：队列描述统计（Table 1）、组间比较（卡方/t 检验/
Mann-Whitney，scipy 缺失时用 pandas 近似并显式声明局限）、缺失与检验异常
报告（`lab_report.abnormal_flag` 与字段缺失率）。只产出观察性描述与差异
检验，不做疗效或因果结论。


## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：描述统计/组间比较/数据质量三段代码模板、scipy 退化声明规则、合规边界。 |
| [`kernel.py`](kernel.py) | `group_compare`（两组构成对比：去重就诊数/组内占比/率差）的惰性 pandas 实现。 |
