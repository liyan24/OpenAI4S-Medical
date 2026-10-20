# `workflows/tcm-association-mining/`

**证-药关联规则挖掘** —— 在乳癖队列上挖掘「证型 → 中药」关联规则：对每条 证型×中药 对计算 support 与 confidence，保留阈值之上的规则并按置信度排序。数据源与 `tcm-cohort-analysis` 同为 SQLite fixture 形式的 HIS 导出物；规则表登记为 artifact。

步骤：`open_session`, `run_python_cell`, `save_artifact`
权限：`kernel:python`, `workspace:write`
声明产物：`syndrome_herb_rules.csv`

| 文件 | 用途 |
| --- | --- |
| `workflow.json` | 带版本的清单：步骤、权限、声明产物、失败条件，以及下面的用例。版本 `1.0.0`。用 JSON 而非 YAML，理由与内核一致；带版本是因为用例能被悄悄改动的基准，跨时间什么也衡量不了。 |

## 用例

| 用例 | 声明结果 | 钉住什么 |
| --- | --- | --- |
| `tcm-association-mining/happy` | `success` | 挖出证-药规则，规则表被写出并登记 |
| `tcm-association-mining/no-rules-above-threshold` | `failure` | 支持度阈值之上无规则时必须失败，不得编造规则 |

## 清单声明的失败条件

- 阈值之上没有任何规则时不得编造规则
- support/confidence 超出 [0, 1] 或分母为 0
- 声明的规则表未被写出
