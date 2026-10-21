---
name: tcm-syndrome-analysis
description: >
  证候分析：证型分布统计、证-症-药共现网络（sidecar pandas 构边表 +
  networkx Louvain 社区发现，networkx 不可用时退化为度数表并明说）、基于
  visit_seq 的证候时序转移（同诊多证型按字典序合并为组合）。回答"证型
  分布/证候与症状药物的关系/证候怎么变"类问题。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 证候分析（Syndrome Analysis）

围绕"证"的三类标准分析：分布、共现结构、时序演变。证候是医生判断的归一
结果（`syndrome.name_std`），不是金标准——结论措辞用"在本书写/归一口径下"。

**铁律：一次性把明细拉进内核（`host.his.query` 内核通道上限 30 万行，
结果留内核不进上下文），用 sidecar 算；禁止逐证型/逐药对往返
`his_query`（实测中这种写法在大 cohort 上会耗尽轮次），也不要用对话面
`his_query` 工具拉记录级明细（硬顶 1 万行且灌入上下文）。**

## 何时使用

- "某病的证型分布""证候和症状/用药的关系""证候随病程怎么变化"类问题；
- 证-症-药共现网络的深度路径查询可配合 tcm-graph-queries。

## 输入

队列范围（同 tcm-cohort-builder 的口径）；分析对象：证型本体
（`is_stage = false`）还是分期证候，需与用户确认。

目录名带连字符，用 `importlib` 导入 sidecar：

```python
import importlib

syn = importlib.import_module("tcm-syndrome-analysis.kernel")
```

## 1) 证型分布（SQL 聚合）

```python
dist = host.his.query(
    "SELECT s.name_std, COUNT(*) AS records, COUNT(DISTINCT s.visit_key) AS visits "
    "FROM syndrome s WHERE s.is_stage = false "
    "AND EXISTS (SELECT 1 FROM visit v WHERE v.visit_key = s.visit_key AND v.dept_id = '013') "
    "GROUP BY s.name_std ORDER BY visits DESC",
    limit=200,
)
dist.to_csv("syndrome_distribution.csv", index=False)
host.save_artifact("syndrome_distribution.csv")
```

## 2) 证-症-药共现网络（sidecar：cooccurrence_edges + network_communities）

一个 cell 完成：拉三类明细 → 堆叠成统一格式 → sidecar 构边表 → 社区发现。
`network_communities` 在 networkx 不可用时返回度数排序表
（`result.attrs["method"] == "degree_fallback"`），此时回复里必须明说
"未做社区发现，以下为共现度数表"。

```python
import pandas as pd

# 证候/症状明细按科室过滤后可直接拉（约 5 万 / 10.8 万行，内核上限 30 万）；
# 药明细 88 万行超上限——先 string_agg 聚成每就诊一行再过线，到内核再展开
sy = host.his.query(
    "SELECT s.visit_key, s.name_std FROM syndrome s "
    "JOIN visit v ON v.visit_key = s.visit_key "
    "WHERE s.is_stage = false AND v.dept_id = '013'",
    limit=60000,
)
sym = host.his.query(
    "SELECT s.visit_key, s.name_std FROM symptom s "
    "JOIN visit v ON v.visit_key = s.visit_key "
    "WHERE s.category = '症状' AND v.dept_id = '013'",
    limit=150000,
)
herb_sets = host.his.query(
    "SELECT v.visit_key, string_agg(DISTINCT h.herb_name_std, ',') AS items "
    "FROM visit v JOIN prescription p ON p.visit_key = v.visit_key "
    "JOIN prescription_herb h ON h.rx_key = p.rx_key "
    "WHERE v.dept_id = '013' GROUP BY v.visit_key",
    limit=60000,  # 聚合后约 4.9 万行；SQLite 快照改用 group_concat(DISTINCT ...)
)
herb = herb_sets.assign(name=herb_sets["items"].str.split(",")).explode("name")
herb = herb[["visit_key", "name"]]

frames = []
for df, kind in ((sy, "证"), (sym, "症"), (herb, "药")):
    part = df.dropna().copy()
    part.columns = ["visit_key", "name"]
    part["kind"] = kind
    frames.append(part)
items = pd.concat(frames, ignore_index=True).drop_duplicates()

edges = syn.cooccurrence_edges(items, min_count=5)
edges.to_csv("cooccurrence_edges.csv", index=False)
host.save_artifact("cooccurrence_edges.csv")

communities = syn.network_communities(edges)
print("method:", communities.attrs["method"])  # "louvain" 或 "degree_fallback"
communities.to_csv("syndrome_network_communities.csv", index=False)
host.save_artifact("syndrome_network_communities.csv")
```

症状聚类（就诊按症状集合分组）复用 tcm-prescription-mining 的
`jaccard_kmedoids`：`records` 传症状明细 DataFrame（visit_key, name_std 两列）
即可，与该 Skill 的"处方聚类"一节同法。

## 3) 证候时序（sidecar：syndrome_transitions）

拉 visit 级明细（patient_key/visit_seq/证型）进内核，一次调用拿到全部时序
统计。同一就诊有多个证型时按字典序合并为组合（如"肝郁气滞+脾虚"）——这是
实测采用的口径，已由 sidecar 固化：

```python
detail = host.his.query(
    "SELECT v.patient_key, v.visit_seq, s.name_std "
    "FROM syndrome s JOIN visit v ON v.visit_key = s.visit_key "
    "WHERE s.is_stage = false AND v.dept_id = '013'",
    limit=60000,  # 乳腺科证候明细约 5 万行；全库 12.9 万行可用 limit=150000
)
result = syn.syndrome_transitions(detail)
print("多次就诊患者:", result["patients_multi"], "证型有变化:", result["patients_changed"])
result["transitions"].to_csv("syndrome_transitions.csv", index=False)
result["paths3"].to_csv("syndrome_paths3.csv", index=False)
host.save_artifact("syndrome_transitions.csv")
host.save_artifact("syndrome_paths3.csv")
```

`transitions` 是相邻（两步）转移计数；`paths3` 是三步路径计数。图库里的
`(Visit)-[:下一次就诊]->(Visit)` 链可表达更长轨迹，需要时用
tcm-graph-queries 的就诊轨迹模板。

## 输出 Artifact 约定

- `syndrome_distribution.csv`：证型分布（records/visits 两列分开，一次就诊
  可有多个证候记录）。
- `cooccurrence_edges.csv` + `syndrome_network_communities.csv`：边表与社区/
  度数表（回复里注明 `method` 是 louvain 还是 degree_fallback）。
- `syndrome_transitions.csv` + `syndrome_paths3.csv`：相邻转移与三步路径
  计数，附多次就诊患者数与变化患者数两个总量。

## 注意

- 统计口径默认 `is_stage = false`；分期证候单列，不与证型本体混排。
- 社区发现结果是**数据共现结构**，需结合临床知识审核，不直接命名"证候
  分型方案"。
- 时序转移是观察性共现序列，不构成疗效或因果推断。
