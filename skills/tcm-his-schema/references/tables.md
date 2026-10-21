# 逐表字段详解

按需加载：只在需要某张表的完整字段语义时阅读对应小节。行数为 2026-10 实测
快照量级，随时间漂移，以 `his_schema` 工具返回为准。

## 关联关系（外键骨架）

```
patient.patient_key 1───n visit.patient_key
dept.dept_id       1───n visit.dept_id
visit.visit_key    1───n diagnosis / syndrome / symptom / lab_report / exam_report / wm_drug
visit.visit_key    1───1 prescription.visit_key
prescription.rx_key 1───n prescription_herb.rx_key（herb 行同时冗余 visit_key）
```

## dept — 科室（2 行）

| 列 | 含义 |
| --- | --- |
| `dept_id` | 科室编码，如 `'013'`（乳腺科） |
| `name` | 科室名称 |

## patient — 患者主索引（约 50,129 行）

| 列 | 含义 |
| --- | --- |
| `patient_key` | 脱敏哈希主键，仅用于分组/关联，不可还原身份 |
| `gender` | 性别 |
| `birth_year` | 出生年（算年龄：`visit_time` 年份减 `birth_year`） |
| `occupation` | 职业（缺失较多） |
| `work_location` | 工作/居住地（缺失较多） |

## visit — 就诊（约 129,084 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊主键 |
| `record_id` | 原始病历号（来源系统编号，不要用它排序推断就诊次序） |
| `patient_key` | 患者外键 |
| `dept_id` | 科室外键 |
| `doctor_key` | 接诊医生（脱敏哈希） |
| `visit_time` | 就诊时间；文本或时间戳，日期筛选一律用字符串比较 |
| `visit_seq` | ETL 重算的患者内就诊序号（1 = 首诊） |
| `first_visit_flag_derived` | ETL 重算的首诊标记（SQLite 中为 0/1） |
| `chief_complaint` | 主诉（自由文本） |
| `present_illness` | 现病史（自由文本） |
| `past_history` | 既往史（自由文本） |
| `tongue_raw` / `pulse_raw` | 舌象/脉象原文；标准化结果在 `symptom` 表 |
| `blood_pressure` | 血压原文，如 `120/80` |
| `raw_json` | 原始病历快照，**隐私红线：不出库、不可查** |

## diagnosis — 诊断（约 200,434 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊外键 |
| `diag_type` | `'tcm'` 中医诊断 / `'wm'` 西医诊断 |
| `name_raw` | 医生原文诊断名 |
| `name_std` | 归一标准诊断名（统计分析用这个） |
| `certainty` | 诊断确定性标记（如"疑似"类表述） |

## syndrome — 证候（约 128,775 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊外键 |
| `name_raw` / `name_std` | 原文 / 归一证候名 |
| `is_stage` | 是否分期证候（阶段标签）；统计证型分布通常过滤 `is_stage = false`（布尔字面量两库兼容，勿写 `= 0`） |
| `confirmed` | 医生确认标记 |

## symptom — 症状与舌脉象（约 814,682 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊外键 |
| `name_std` | 标准化名称 |
| `category` | `'舌质'` / `'舌苔'` / `'舌形'` / `'脉象'` / `'症状'` |
| `source` | 来源（结构化录入/文本抽取等） |

做"症状"挖掘时一般取 `category = '症状'`；舌脉分析取对应四类。

## prescription — 处方头（约 129,084 行，与 visit 一对一）

| 列 | 含义 |
| --- | --- |
| `rx_key` | 处方主键 |
| `visit_key` | 就诊外键（一对一） |
| `drug_form` | 剂型（汤剂/颗粒等） |
| `doses` | 剂数 |
| `decoction` | 煎法/用法 |
| `matched_formula` | ETL 规则匹配到的经典方剂名（可空） |
| `match_score` | 匹配得分，越高越接近原方 |

## prescription_herb — 处方明细（约 2,819,354 行，538 个标准药名）

| 列 | 含义 |
| --- | --- |
| `rx_key` | 处方外键 |
| `visit_key` | 冗余就诊外键（便于免 join 过滤） |
| `herb_name_std` | 标准药名（分析用这个） |
| `herb_name_raw` | 原文药名 |
| `processing` | 炮制（如"炒""炙"） |
| `dose_value` / `dose_unit` | 剂量数值与单位 |

大表：任何读取都先在 SQL 里 `GROUP BY` 聚合。

## lab_report — 检验（约 72,515 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊外键 |
| `item_name` | 检验项目名 |
| `result` / `unit` | 结果与单位（`result` 可能是文本，转数值用 `CAST` 需方言兼容处理） |
| `ref_range` | 参考范围原文 |
| `abnormal_flag` | 异常标记（数据质量与异常率分析的入口） |

## exam_report — 检查（约 23,642 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊外键 |
| `name` | 检查名称（如超声、钼靶） |
| `site` | 部位 |
| `finding` / `conclusion` | 所见 / 结论（自由文本） |

## wm_drug — 西药（约 26,264 行）

| 列 | 含义 |
| --- | --- |
| `visit_key` | 就诊外键 |
| `name` | 药品名 |
| `dosage_form` | 剂型 |

## terminology — 术语归一台账（约 4,873 行）

人工审核的 `raw → std` 映射表，是解释归一结果的权威依据。

| 列 | 含义 |
| --- | --- |
| `term_type` | `'诊断'` / `'证候'` / `'药名'` / `'症状'` |
| `raw` | 原文写法 |
| `std` | 归一标准名 |
| `processing` | 药名的炮制归并说明 |
| `scope` / `status` | 适用范围 / 审核状态 |

用法示例：一个标准证型名下汇聚了哪些原文写法——
`SELECT raw, status FROM terminology WHERE term_type = '证候' AND std = '肝郁气滞'`。
