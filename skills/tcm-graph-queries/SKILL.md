---
name: tcm-graph-queries
description: >
  Neo4j 中医知识图谱查询模板集：证→方→药传导链、疾病-证型-症状共现子图、
  患者就诊轨迹（"下一次就诊"链）、医生处方风格画像，每个模板给出参数化
  Cypher 与 host.tcm.cypher / tcm_graph_query 调用方式。图路径类问题优先
  走图库，共现统计类走 SQL。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 图谱查询模板（Neo4j Cypher）

图库（Neo4j）承载实体与关系的路径结构：10 类节点、9 类中文关系。**路径/
传导/轨迹类查询走图库**；纯频次与共现统计走 SQL（更快，事实标准在 SQL 侧）。

## 何时使用

- "某证型通过什么方剂用到什么药"（传导链）；
- "某疾病的证型-症状全貌"（共现子图）；
- "患者多次就诊的演变轨迹"（下一次就诊链）；
- "各位医生的处方风格差异"（医生画像）。

## 访问方式

```python
schema = host.tcm.schema()          # 节点标签/关系类型/属性样例（权威来源）
df = host.tcm.cypher(
    "MATCH (d:Dept) RETURN d.dept_id AS dept_id, d.name AS name",
    limit=100,
)                                    # 只读 Cypher，返回 pandas DataFrame
```

对话面等价物：原生工具 `tcm_graph_query`（`action: "schema" | "query"`）。

图骨架（关系类型为中文）：

```
(Patient)-[:就诊]->(Visit)-[:属于科室]->(Dept)
(Visit)-[:接诊医生]->(Doctor)
(Visit)-[:诊断为]->(DiseaseTCM | DiseaseWM)
(Visit)-[:辨证为]->(Syndrome)
(Visit)-[:表现为]->(Symptom{name, category})
(Visit)-[:开出]->(Formula{rx_key, name, match_score})-[:包含{processing, dose_value, dose_unit}]->(Herb)
(Visit)-[:下一次就诊]->(Visit)
```

## 模板 1：证 → 方 → 药传导链

某证型下最常用的方与药（`$syndrome` 为占位符，用法见"参数化约定"）：

```python
syndrome_herbs = host.tcm.cypher(
    "MATCH (s:Syndrome {name: '肝郁气滞'})<-[:辨证为]-(v:Visit)"
    "-[:开出]->(f:Formula)-[r:包含]->(h:Herb) "
    "RETURN f.name AS formula, h.name AS herb, count(*) AS n "
    "ORDER BY n DESC",
    limit=500,
)
```

## 模板 2：疾病-证型-症状共现子图

某西医疾病的证型与症状谱（`DiseaseWM` 可换 `DiseaseTCM`）：

```python
subgraph = host.tcm.cypher(
    "MATCH (d:DiseaseWM {name: '乳腺增生'})<-[:诊断为]-(v:Visit) "
    "OPTIONAL MATCH (v)-[:辨证为]->(s:Syndrome) "
    "OPTIONAL MATCH (v)-[:表现为]->(sym:Symptom) "
    "RETURN s.name AS syndrome, sym.name AS symptom, "
    "       sym.category AS category, count(*) AS n "
    "ORDER BY n DESC",
    limit=500,
)
```

## 模板 3：患者就诊轨迹

沿"下一次就诊"链展开一位患者的就诊序列（`patient_key` 为脱敏哈希）：

```python
trajectory = host.tcm.cypher(
    "MATCH (p:Patient {patient_key: '<patient_key>'})-[:就诊]->(v0:Visit) "
    "WHERE v0.visit_seq = 1 "
    "MATCH path = (v0)-[:下一次就诊*0..10]->(v:Visit) "
    "RETURN v.visit_key AS visit_key, v.visit_time AS visit_time, "
    "       v.visit_seq AS visit_seq, v.dept_id AS dept_id "
    "ORDER BY v.visit_seq",
    limit=200,
)
```

## 模板 4：医生处方风格画像

每位医生的高频药与平均药味数（医生为脱敏标识，只做群体风格比较）：

```python
doctor_style = host.tcm.cypher(
    "MATCH (doc:Doctor)<-[:接诊医生]-(v:Visit)-[:开出]->(f:Formula)"
    "-[:包含]->(h:Herb) "
    "RETURN doc.doctor_key AS doctor, h.name AS herb, count(*) AS n "
    "ORDER BY doctor, n DESC",
    limit=500,
)
```

## 参数化约定

模板中的字面量（证型名、疾病名、patient_key）用 Python 变量替换后再传入；
替换值必须来自受控词表（`terminology` 台账、前一步查询结果），**不要拼接
用户自由输入原文**，拼接前用 `value.replace("'", "\\'")` 转义单引号。

## 输出 Artifact 约定

- 结果 DataFrame 存 CSV（如 `syndrome_herb_chains.csv`）并
  `host.save_artifact(...)`；路径类结果在回复里用表格呈现 Top 行。
- 图查询与 SQL 结果口径不一致时，以 SQL 为准并在回复里说明差异（图库是
  ETL 投影，可能滞后）。

## 注意

- 只读：写操作关键字会被护栏拒绝；`host.tcm.cypher` 的 `limit` 默认 1000。
- 共现统计类需求（频次、关联规则）不要用图库做全图扫描——走
  tcm-prescription-mining / tcm-syndrome-analysis 的 SQL 路径。
- 轨迹查询的返回行是患者级数据：只用于群体统计，不展示可识别个案细节。
