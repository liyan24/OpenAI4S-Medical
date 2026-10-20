# `workflows/tcm-cohort-analysis/`

**乳腺科乳癖患者证型分布与用药规律分析** —— 典型的中医描述性科研流程：队列筛选（科室 = 乳腺科，诊断 = 乳癖）→ 证型分布 → 用药频次 → 表格 → 结论。基准在离线环境运行、没有真实数据库，因此 cell 以 SQLite fixture 的形式自建 HIS 导出物——正是 `his_query` 的 SQLite 回退所面向的形状——两条产出都登记为 artifact，并携带指回导出物的 lineage。

步骤：`open_session`, `run_python_cell`, `save_raw`, `save_derived`, `save_artifact`, `assert_lineage`
权限：`kernel:python`, `workspace:write`
声明产物：`his_demo.sqlite`, `syndrome_distribution.csv`, `herb_frequency.csv`

| 文件 | 用途 |
| --- | --- |
| `workflow.json` | 带版本的清单：步骤、权限、声明产物、失败条件，以及下面的用例。版本 `1.0.0`。用 JSON 而非 YAML，理由与内核一致；带版本是因为用例能被悄悄改动的基准，跨时间什么也衡量不了。 |

## 用例

| 用例 | 声明结果 | 钉住什么 |
| --- | --- | --- |
| `tcm-cohort-analysis/happy` | `success` | 队列 → 证型分布 → 用药频次，每条产出都可追溯到 HIS 导出物 |
| `tcm-cohort-analysis/empty-cohort` | `failure` | 队列筛选匹配不到任何患者时必须失败，不得编造分布 |

## 清单声明的失败条件

- 队列为空时不得编造证型分布
- 声明的产物未被写出
- 证型分布/用药频次缺少指向 HIS 导出物的 lineage 边
