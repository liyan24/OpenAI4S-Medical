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

# 2) 药-药关联规则：按队列规模分两档——
#    明细 ≤30 万行（内核通道上限）：直拉进内核用 sidecar；
#    更大（乳腺科全量药明细 88 万行）：SQL 自连接预聚合共现对，再算指标。
pair_counts = host.his.query(
    "SELECT a.herb_name_std AS herb_a, b.herb_name_std AS herb_b, "
    "COUNT(DISTINCT a.visit_key) AS count "
    "FROM prescription_herb a "
    "JOIN prescription_herb b "
    "ON a.visit_key = b.visit_key AND a.herb_name_std < b.herb_name_std "
    "WHERE a.visit_key IN (SELECT visit_key FROM visit WHERE dept_id = '013') "
    "GROUP BY 1, 2 ORDER BY count DESC",
    limit=300000,
)
total = host.his.query(
    "SELECT COUNT(*) AS n FROM visit WHERE dept_id = '013'"
)["n"][0]  # 队列就诊数（=处方数，两者一对一）
freq_map = dict(zip(freq["herb_name_std"], freq["visits"]))
pair_counts["support"] = pair_counts["count"] / total
pair_counts["confidence"] = pair_counts["count"] / pair_counts["herb_a"].map(freq_map)
pair_counts["lift"] = pair_counts["confidence"] / (
    pair_counts["herb_b"].map(freq_map) / total
)
rules = pair_counts[pair_counts["support"] >= 0.05]
rules.head(20)

# 3) 证-药关联：左证右药，同一就诊内共现。证候明细小（全库 12.9 万行），
#    大队列同样在 SQL 里配对聚合：
syndrome_herb = host.his.query(
    "SELECT s.name_std AS syndrome, h.herb_name_std AS herb, "
    "COUNT(DISTINCT s.visit_key) AS count "
    "FROM syndrome s JOIN prescription_herb h ON h.visit_key = s.visit_key "
    "WHERE s.is_stage = false "
    "AND s.visit_key IN (SELECT visit_key FROM visit WHERE dept_id = '013') "
    "GROUP BY 1, 2 ORDER BY count DESC",
    limit=300000,
)

# 4) 经典方匹配概况（prescription 全表 12.9 万行，可直拉）
rx = host.his.query(
    "SELECT rx_key, matched_formula, match_score FROM prescription",
    limit=150000,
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
# 明细 88 万行超内核上限，先在 SQL 里聚合成"每就诊一行、药名逗号连接"
# （PG 用 string_agg；SQLite 快照没有 string_agg，用 group_concat(DISTINCT ...)）
sets = host.his.query(
    "SELECT v.visit_key, string_agg(DISTINCT h.herb_name_std, ',') AS herbs "
    "FROM visit v "
    "JOIN prescription p ON p.visit_key = v.visit_key "
    "JOIN prescription_herb h ON h.rx_key = p.rx_key "
    "WHERE v.dept_id = '013' GROUP BY v.visit_key",
    limit=60000,  # 聚合后约 4.9 万行
)
records = [set(s.split(",")) for s in sets["herbs"]]
# O(n²) 距离矩阵：全量 4.9 万张处方需约 19GB 内存，先定种子抽样再聚类
import random

rng = random.Random(42)
records = rng.sample(records, 5000)
clusters = mining.jaccard_kmedoids(records, features=100, k=5, seed=42)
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

- `cohort_flow.json`：逐步纳排口径，分别记录患者数与去重就诊数；两者不得混用。
- `cohort_visits.csv`：最终队列的脱敏 visit_key、patient_key 与科室/时间口径，仅用于本次隔离会话复核，不进入对外分享内容。
- `analysis_parameters.json`：分析单位、科室实际取值、证型过滤、visit 内去重、min_support、min_confidence、SQL 聚合口径和最终队列分母 N。
- `association_rules.csv` / `syndrome_herb_rules.csv`：规则表（含 antecedent、
  consequent、count、support、confidence、lift，缺一不可）。统一以最终队列去重
  就诊数 N 为 support 分母；confidence=count(A∪B)/count(A)，
  lift=confidence/(count(B)/N)。药-药共现对在同一 visit 内先对药名去重。
- `herb_frequencies.csv`：按就诊覆盖统计频次和覆盖率。
- `formula_match_summary.csv`：仅在 matched_formula/match_score 实际可用时输出；
  否则在参数和论文局限性中说明，不生成虚构的匹配结果。
- `prescription_clusters.csv`：聚类概况（规模 + 代表药及类内比例）。
- 统计图必须由真实 CSV 通过 Python/R Cell 生成；框架示意图不能替代统计证据。
- 论文采用 IMRaD，结果数值必须进入 analysis_manifest.json / claims.json 并通过
  确定性校验。无规则达标时保留带表头 CSV，报告空结果及阈值影响，不编造结果。
- 回复中给出 top 规则的临床可读解读，并注明"关联规则反映共现关系，不代表
  疗效或因果关系"。

## 注意

- **禁止逐药对/逐证型往返 `his_query`**：一次性把队列明细或 SQL 聚合表拉进
  内核，再调 sidecar 计算。逐对往返会在大 cohort 上耗尽轮次（实测教训）。
- `prescription_herb` 有 280 万行：不加队列过滤时务必用 SQL 聚合（频次），
  明细只拉队列子集。明细用内核通道 `host.his.query(..., limit=...)`（上限
  30 万行，留内核内存）；对话面 `his_query` 工具硬顶 1 万行且入上下文，
  只用于聚合小结果。队列明细超过 30 万行时在 SQL 里先聚合。
- 规则解读时报告支持度计数（`count`），样本量小的规则（count 个位数）不做
  临床推断，也避免可识别风险。
