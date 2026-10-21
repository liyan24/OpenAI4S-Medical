---
name: tcm-prescription-mining
description: >
  处方用药规律挖掘：用药频次（按就诊覆盖）、药-药与证-药关联规则
  （support/confidence/lift，纯 pandas sidecar 实现）、经典方匹配
  （matched_formula/match_score）分析。大表在 SQL 里聚合，规则在内核里算，
  只把摘要写成 Artifact。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 处方挖掘（Prescription Mining）

回答"这个队列常用什么药、哪些药经常一起用、哪些证型对应哪些药、经典方用
得怎么样"。关联规则反映的是**共现关系，不是疗效或因果**——结论措辞必须
守住这条边界。

## 何时使用

- "用药规律/核心药对/证-药关联/经方使用情况"类问题；
- 通常接在 tcm-cohort-builder 之后：先确定队列（一组 visit_key），再挖掘。

## 输入

队列范围（visit_key 集合或等价的 SQL 过滤条件）、规则类型（药-药 /
证-药 / 症-证）、`min_support`（默认 0.03）与 `min_confidence`（默认 0.3）。

## 用法（一个 cell 完成计算）

目录名带连字符，用 `importlib` 导入 sidecar：

```python
import importlib

mining = importlib.import_module("tcm-prescription-mining.kernel")

# 1) 用药频次：SQL 里聚合，只拉回每药一行
freq = host.his.query(
    "SELECT herb_name_std, COUNT(DISTINCT visit_key) AS visits "
    "FROM prescription_herb GROUP BY herb_name_std ORDER BY visits DESC",
    limit=200,
)

# 2) 药-药关联规则：拉队列的处方明细进内核（可按队列过滤），在内核里挖
herbs = host.his.query(
    "SELECT visit_key, herb_name_std FROM prescription_herb "
    "WHERE visit_key IN (SELECT visit_key FROM visit WHERE dept_id = '013')",
    limit=10000,
)
rules = mining.association_rules(
    herbs, group_col="visit_key", item_col="herb_name_std",
    min_support=0.05, min_confidence=0.4,
)
rules.head(20)

# 3) 证-药关联：左证右药，同一就诊内共现
syndromes = host.his.query(
    "SELECT visit_key, name_std FROM syndrome WHERE is_stage = false",
    limit=10000,
)
syndrome_herb = mining.cross_association_rules(
    syndromes, herbs, left_col="name_std", right_col="herb_name_std",
    min_support=0.05, min_confidence=0.4,
)

# 4) 经典方匹配概况
rx = host.his.query(
    "SELECT rx_key, matched_formula, match_score FROM prescription",
    limit=10000,
)
formula_summary = mining.formula_match_summary(rx)
formula_summary.to_csv("formula_match_summary.csv", index=False)
host.save_artifact("formula_match_summary.csv")
```

## 处方聚类（jaccard_kmedoids）

`jaccard_kmedoids(records, features, k, seed)` 是通用的 Jaccard 距离
k-medoids 风格聚类（纯 numpy/pandas、定 seed 可复现）：处方按药味集合聚类，
也适用于就诊症状集合（见 tcm-syndrome-analysis）。`records` 可以是集合列表，
也可以是（记录 ID, 项目）两列的 DataFrame；`features` 限制词表（整数 = 按
频次取 Top-N）。返回每类一行：规模、medoid（代表处方行号）、`top_items`
（类内比例，如 `柴胡(0.82)`）；逐记录归属在 `summary.attrs["assignments"]`。

```python
import importlib

mining = importlib.import_module("tcm-prescription-mining.kernel")
herbs = host.his.query(
    "SELECT visit_key, herb_name_std FROM prescription_herb "
    "WHERE visit_key IN (SELECT visit_key FROM visit WHERE dept_id = '013')",
    limit=10000,
)
clusters = mining.jaccard_kmedoids(herbs, features=100, k=5, seed=42)
clusters.to_csv("prescription_clusters.csv", index=False)
host.save_artifact("prescription_clusters.csv")
```

距离矩阵是 O(n²) 内存：队列超过几千条时先抽样再聚类，并在回复里注明抽样
口径。聚类是数据结构探索，类标签需结合临床知识命名。

## Sidecar 函数

- `herb_frequencies(frame, herb_col, top_n)`：每味药的就诊覆盖数/占比/平均
  剂量（按就诊去重计数，不是按行）。
- `association_rules(frame, group_col, item_col, min_support, min_confidence,
  max_rules, bidirectional)`：两项关联规则，返回
  antecedent/consequent/count/support/confidence/lift 的 DataFrame。
- `cross_association_rules(left, right, ...)`：两个项目空间之间的有向规则
  （证→药、症→证），左框与右框按 `group_col` 对齐同一就诊。
- `jaccard_kmedoids(records, features, k, seed)`：Jaccard 距离 k-medoids
  风格聚类，处方/症状集合通用。
- `formula_match_summary(frame, top_n)`：经典方匹配分布与未匹配占比
  （`match_score` 越高越接近原方）。

## 输出 Artifact 约定

- `association_rules.csv` / `syndrome_herb_rules.csv`：规则表（含 support/
  confidence/lift 三列，缺一不可）。
- `herb_frequencies.csv`、`formula_match_summary.csv`：频次与经方概况。
- `prescription_clusters.csv`：聚类概况（规模 + 代表药及类内比例）。
- 回复中给出 top 规则的临床可读解读，并注明"关联规则反映共现关系，不代表
  疗效或因果关系"。

## 注意

- **禁止逐药对/逐证型往返 `his_query`**：一次性把队列明细或 SQL 聚合表拉进
  内核，再调 sidecar 计算。逐对往返会在大 cohort 上耗尽轮次（实测教训）。
- `prescription_herb` 有 280 万行：不加队列过滤时务必用 SQL 聚合（频次），
  明细只拉队列子集；`limit=10000` 是硬顶，队列更大时在 SQL 里先聚合或在
  摘要层面迭代。
- 规则解读时报告支持度计数（`count`），样本量小的规则（count 个位数）不做
  临床推断，也避免可识别风险。
