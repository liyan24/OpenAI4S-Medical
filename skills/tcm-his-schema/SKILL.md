---
name: tcm-his-schema
description: >
  中医 HIS 数据字典：12 张临床表白名单的字段语义、行数规模、关键编码与
  his_query 方言注意。凡是要写 HIS SQL 或解释查询结果，先读本 Skill。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 中医 HIS 数据字典

本院 HIS 科研数据集：约 12.9 万次就诊、5 万患者，乳腺科等 2 个科室。任何涉及
临床数据的查询、统计、挖掘任务，先用本字典确认表结构，不要凭猜测写列名。

## 何时使用

- 要写 `his_query` / `host.his.query` 的 SQL 之前；
- 要解释查询结果中编码字段（如 `diag_type`、`symptom.category`）的含义时；
- 其他 tcm-* Skill（队列、挖掘、统计）共同的地基，按需配合加载。

## 访问方式

```python
schema = host.his.schema()          # 表白名单与列清单（权威来源，以此为准）
visits = host.his.query(
    "SELECT visit_key, dept_id, visit_time FROM visit WHERE dept_id = '013'",
    limit=1000,
)                                    # 返回 pandas DataFrame，留在内核不进上下文
```

对话面也可用原生工具 `his_schema`（无参数）与 `his_query`（SELECT-only，
`limit` 默认 1000、上限 10000，返回 `{columns, rows, rowcount, truncated,
source}`，`source` 标明当前命中 PostgreSQL 还是 SQLite 快照）。

**明细走内核，聚合走工具**：`his_query` 工具的结果会进入模型上下文（硬顶
1 万行且会被截断），只适合聚合后的**小结果**。记录级明细（聚类、网络、
时序需要的就诊/药名集合）一律在内核 cell 里用 `host.his.query` 拉取——
内核通道上限 30 万行，结果留在内核内存不进上下文。实测教训：用工具拉
明细会灌爆上下文并让后续推理退化。

## 表概览与规模

| 表 | 行数（约） | 一行是什么 |
| --- | --- | --- |
| `dept` | 2 | 科室（乳腺科 `013` 等） |
| `patient` | 50,129 | 患者主索引（脱敏） |
| `visit` | 129,084 | 一次就诊（主诉/病史/舌脉/血压） |
| `diagnosis` | 200,434 | 一条诊断（中医 `tcm` 或西医 `wm`） |
| `syndrome` | 128,775 | 一条证候记录 |
| `symptom` | 814,682 | 一条标准化症状/舌脉象 |
| `prescription` | 129,084 | 一张处方头（与 visit 一对一） |
| `prescription_herb` | 2,819,354 | 一味药（538 个标准药名） |
| `lab_report` | 72,515 | 一条检验项目 |
| `exam_report` | 23,642 | 一条检查报告 |
| `wm_drug` | 26,264 | 一条西药用药 |
| `terminology` | 4,873 | 人工审核的术语归一台账 |

## 关键编码速查

- `diagnosis.diag_type`：`'tcm'` 中医诊断 / `'wm'` 西医诊断；`name_std` 为归一
  标准名，`name_raw` 为医生原文。
- `symptom.category`：`'舌质'` / `'舌苔'` / `'舌形'` / `'脉象'` / `'症状'`；
  做症状挖掘时通常要按 category 过滤。
- `syndrome.is_stage`：是否"分期证候"（阶段标签而非证型本体）；`confirmed`
  为医生确认标记。统计证型分布时一般取 `is_stage = false`（布尔字面量写法
  见方言注意）。
- `prescription.matched_formula` / `match_score`：ETL 阶段用规则匹配到的经典
  方剂名与匹配得分，得分越高越接近原方；为空表示未匹配到经典方。
- `visit.visit_seq` / `visit.first_visit_flag_derived`：ETL 按患者就诊时间**重算**
  的序号与首诊标记，以它们为准，不要自己按 `record_id` 排序推断。
- `terminology`：`term_type` ∈ `'诊断'/'证候'/'药名'/'症状'`，`raw→std` 的归一
  映射经人工审核（`status`/`scope` 字段），遇到生僻写法先查它。

## SQL 方言注意

- 仅允许 `SELECT`（含 `WITH`）；多语句、写操作会被护栏拒绝。
- 主库 PostgreSQL 16，失败时自动回退 SQLite 快照：**写两者兼容的 SQL**——
  避免 PG 专有函数（`date_trunc`、`ILIKE`、`::`  casts 等）；`visit_time` 可能是
  文本也可能是时间戳，日期筛选用字符串比较（`visit_time >= '2021-01-01'`）。
- 布尔列统一写 `= false` / `= true`：PostgreSQL 拒绝 `is_stage = 0`（整数字面量
  不能隐式转布尔），SQLite 3.23+ 接受 `true`/`false` 字面量，因此这一写法两库
  兼容；不要写 `= 0`（PG 报错）或 `IS FALSE`（口语化但非必需）。
- 集合聚合两库不兼容：PG 用 `string_agg(DISTINCT x, ',')`，SQLite 快照用
  `group_concat(DISTINCT x)`——这是"每就诊一行药名集合"模式的唯一方言分歧点，
  主库在线时按 PG 写即可（结果 `source` 字段会标明实际命中的库）。
- `EXCEPT`、`LIMIT`、子查询、`WITH` 语法两库一致可放心用；但避免 PG 专有函数
  （`date_trunc` 等在 SQLite 不可用）——日期过滤一律字符串比较（`visit_time`
  为文本/时间戳混合，`visit_time >= '2021-01-01'` 两库行为一致）。
- 大表（`prescription_herb` 280 万行）务必聚合后取回：`GROUP BY` 在 SQL 里做，
  只把摘要拉进内核；`limit` 只是上限保险，不是分页工具。
- `visit.raw_json` 是原始病历快照，**默认不出库、不可查**（隐私红线）；主诉、
  病史等结构化字段已在 `visit` 表的独立列中。

## 隐私红线

`patient_key` / `doctor_key` 是脱敏哈希，只用于分组计数，不得尝试关联还原
身份；统计结果分组样本量过小时注意可识别风险。详细契约见系统提示中的 HIS
隐私条款。

## 逐表字段详解

需要某张表的完整字段清单、取值样例与关联关系（外键）时，阅读
[references/tables.md](references/tables.md)——按需加载，不必每次读全。
