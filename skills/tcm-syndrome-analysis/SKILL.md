---
name: tcm-syndrome-analysis
description: >
  证候分析：证型分布统计、证-症-药共现网络（networkx Louvain 社区发现，
  缺 networkx 时退化为 pandas 共现矩阵并明说）、基于 visit_seq 与"下一次
  就诊"关系的证候时序演变。回答"证型分布/证候与症状药物的关系/证候怎么
  变"类问题。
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

## 何时使用

- "某病的证型分布""证候和症状/用药的关系""证候随病程怎么变化"类问题；
- 证-症-药共现网络的深度路径查询可配合 tcm-graph-queries。

## 输入

队列范围（同 tcm-cohort-builder 的口径）；分析对象：证型本体
（`is_stage = 0`）还是分期证候，需与用户确认。

## 1) 证型分布（SQL 聚合）

```python
dist = host.his.query(
    "SELECT s.name_std, COUNT(*) AS records, COUNT(DISTINCT s.visit_key) AS visits "
    "FROM syndrome s WHERE s.is_stage = 0 "
    "AND EXISTS (SELECT 1 FROM visit v WHERE v.visit_key = s.visit_key AND v.dept_id = '013') "
    "GROUP BY s.name_std ORDER BY visits DESC",
    limit=200,
)
```

## 2) 证-症-药共现网络（Louvain 社区发现）

先拉队列内三类实体明细进内核，构图后用 Louvain；**networkx 不在当前内核
环境时，退化为 pandas 共现矩阵**（只算 Top 共现对），并在回复里明说
"未做社区发现，以下为共现频次表"。

```python
sy = host.his.query(
    "SELECT visit_key, name_std FROM syndrome WHERE is_stage = 0", limit=10000
)
sym = host.his.query(
    "SELECT visit_key, name_std FROM symptom WHERE category = '症状'", limit=10000
)
herb = host.his.query(
    "SELECT visit_key, herb_name_std FROM prescription_herb", limit=10000
)

try:
    import networkx as nx

    have_nx = True
except ImportError:
    have_nx = False

import pandas as pd

frames = []
for df, kind in ((sy, "证"), (sym, "症"), (herb, "药")):
    part = df.dropna().copy()
    part.columns = ["visit_key", "name"]
    part["kind"] = kind
    frames.append(part)
items = pd.concat(frames, ignore_index=True).drop_duplicates()

if have_nx:
    import itertools

    graph = nx.Graph()
    for visit_key, group in items.groupby("visit_key"):
        names = sorted(set(group["name"]))
        for a, b in itertools.combinations(names, 2):
            if graph.has_edge(a, b):
                graph[a][b]["weight"] += 1
            else:
                graph.add_edge(a, b, weight=1)
    core = [e for e in graph.edges(data=True) if e[2]["weight"] >= 5]
    core_graph = nx.Graph()
    core_graph.add_edges_from(core)
    communities = nx.community.louvain_communities(core_graph, weight="weight", seed=42)
    membership = {
        node: index
        for index, community in enumerate(communities)
        for node in community
    }
    summary = pd.Series(membership).rename("community").to_frame()
    summary.to_csv("syndrome_network_communities.csv")
    host.save_artifact("syndrome_network_communities.csv")
else:
    # 退化路径：Top 共现对频次表，不做社区发现
    pairs = (
        items.merge(items, on="visit_key")
        .query("name_x < name_y")
        .groupby(["name_x", "name_y"])
        .size()
        .rename("cooccurrence")
        .sort_values(ascending=False)
        .head(100)
        .reset_index()
    )
    pairs.to_csv("cooccurrence_pairs.csv", index=False)
    host.save_artifact("cooccurrence_pairs.csv")
```

## 3) 证候时序（visit_seq / 下一次就诊）

按患者与就诊序号排布证型，统计转移频次；SQL 自连接一次完成：

```python
transitions = host.his.query(
    "SELECT a.name_std AS from_syndrome, b.name_std AS to_syndrome, COUNT(*) AS n "
    "FROM syndrome a "
    "JOIN visit va ON va.visit_key = a.visit_key "
    "JOIN visit vb ON vb.patient_key = va.patient_key AND vb.visit_seq = va.visit_seq + 1 "
    "JOIN syndrome b ON b.visit_key = vb.visit_key "
    "WHERE a.is_stage = 0 AND b.is_stage = 0 "
    "GROUP BY a.name_std, b.name_std ORDER BY n DESC",
    limit=200,
)
transitions.to_csv("syndrome_transitions.csv", index=False)
host.save_artifact("syndrome_transitions.csv")
```

图库里的 `(Visit)-[:下一次就诊]->(Visit)` 链可表达更长轨迹，需要时用
tcm-graph-queries 的就诊轨迹模板。

## 输出 Artifact 约定

- `syndrome_distribution.csv`：证型分布（records/visits 两列分开，一次就诊
  可有多个证候记录）。
- `syndrome_network_communities.csv` 或 `cooccurrence_pairs.csv`：网络社区
  归属或共现对表（用哪个取决于 networkx 是否可用，回复里注明）。
- `syndrome_transitions.csv`：证型转移频次表。

## 注意

- 统计口径默认 `is_stage = 0`；分期证候单列，不与证型本体混排。
- 社区发现结果是**数据共现结构**，需结合临床知识审核，不直接命名"证候
  分型方案"。
- 时序转移是观察性共现序列，不构成疗效或因果推断。
