# TCM HIS Schema Skill

本院中医 HIS 科研数据的数据字典 Skill：12 张临床表白名单的字段语义、行数
规模、关键编码（`diag_type`、`symptom.category`、`is_stage`、`match_score`
等）与 `his_query` 的 PostgreSQL/SQLite 双方言注意事项。任何要写 HIS SQL
的任务先加载它。


## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：表概览、编码速查、方言与隐私红线、访问示例。 |
| [`references/`](references/) | 逐表字段详解（`tables.md`），按需加载。 |
